"""Inbound webhooks from Webex and the contact-center platforms (ADR 0010, 0017, 0018, 0032).

Authenticated by signature, not by an admin session. Every route here is a declaration: it
depends on a gate made by ``webhook_gate(resolver)`` (``app.web.webhook_gate``, ADR 0124) that
checks the address, the content type, the size, the signature, the time and the limits, and hands
the route a verified ``Delivery``; a route verifies nothing itself, and a test fails for one
without a gate. The
secret is configured per installation (``WEBEX_WEBHOOK_SECRET``, ``WXCC_WEBHOOK_SECRET``) or per
organisation's connection; without it the endpoint does not exist (404). A contact-center
platform's check and parsing come from its adapter (``contact_centers.INBOUND``); a kind without
an adapter is a 404 too. Unknown meetings, tasks and event types, and events seen before
(replays: per platform and organisation, by the event's identifier or else by the hash of its
verified body, ADR 0124 point 7), are acknowledged and ignored, so the platforms do not retry. A
verified event at a paused address is dropped by the gate with the same 204 (point 9) and not
noted. Every other verified webhook is told to the delivery ledger (accepted, a duplicate or
unknown work, points 10 and 12) and noted as its platform's latest inbound event, for
*Koppelingen* and *System status* (ADR 0082 point 5).

    POST /webhooks/webex                   meetings started/ended, participants joined/left
    POST /webhooks/webex/{org}             the same, at an organisation's own Webex connection
                                           (ADR 0131 point 7): its meetings only
    POST /webhooks/contact-center/{kind}/{org}  an organisation's own connection (ADR 0032)
    POST /webhooks/contact-center/{kind}/{org}/messages  the deliveries of a conversation's
                                           messages, with a secret of their own (ADR 0124 point 15)
    POST /webhooks/contact-center/{kind}   task created/connected/ended/failed
    POST /webhooks/wxcc                    alias of /webhooks/contact-center/webex_cc
"""

from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request
from starlette.responses import Response

from app.adapters.webhooks import (
    CONTACT_CENTER_PATH,
    MESSAGES_SUFFIX,
    WEBEX_PATH,
    WXCC_INBOUND,
    ContactCenterWebhook,
    InboundWebhook,
)
from app.adapters.wxcc_chat import chat_key
from app.domain.call_chat import ChatEvent
from app.domain.call_chat_service import CallChatService
from app.domain.connection_health import InboundEvent, Platform
from app.domain.integration import EventOutcome, IntegrationService
from app.domain.integration_health import IntegrationHealthService
from app.domain.ports import Clock
from app.domain.webhook_replay import scope_of
from app.web.webhook_gate import (
    Delivery,
    acknowledged,
    alias_address,
    installation_address,
    key_of,
    messages_address,
    organisation_address,
    webex_address,
    webex_organisation_address,
    webhook_gate,
)
from app.web.webhook_ledger import note_outcome

router = APIRouter(include_in_schema=False)
log = structlog.get_logger()

WebexDelivery = Annotated[Delivery[InboundWebhook], Depends(webhook_gate(webex_address))]
WebexOrganisationDelivery = Annotated[
    Delivery[InboundWebhook], Depends(webhook_gate(webex_organisation_address))
]
InstallationDelivery = Annotated[
    Delivery[ContactCenterWebhook], Depends(webhook_gate(installation_address))
]
AliasDelivery = Annotated[Delivery[ContactCenterWebhook], Depends(webhook_gate(alias_address))]
OrganisationDelivery = Annotated[
    Delivery[ContactCenterWebhook], Depends(webhook_gate(organisation_address))
]
MessagesDelivery = Annotated[
    Delivery[ContactCenterWebhook], Depends(webhook_gate(messages_address))
]


def _service(request: Request) -> IntegrationService:
    """Return the application's integration service."""
    service: IntegrationService = request.app.state.integration_service
    return service


@router.post(WEBEX_PATH)
async def webex(request: Request, delivery: WebexDelivery) -> Response:
    """Record a Webex meeting or participant event."""
    return await _record_meeting_event(request, delivery)


@router.post(WEBEX_PATH + "/{org}")
async def organisation_webex(request: Request, delivery: WebexOrganisationDelivery) -> Response:
    """Record a meeting event of an organisation's own Webex connection (ADR 0131 point 7).

    Verified with that connection's webhook secret; the meeting is looked up only among the
    organisation's bookings whose meeting its own connection made. An unknown organisation,
    or one without a webhook secret, is a 404.
    """
    return await _record_meeting_event(request, delivery)


async def _record_meeting_event(request: Request, delivery: Delivery[InboundWebhook]) -> Response:
    """Parse and record one verified meeting event; the address's organisation limits the lookup."""
    inbound = delivery.address.inbound
    event = inbound.parse(delivery.payload)
    outcome = EventOutcome.IGNORED
    if event is not None:
        outcome = await _service(request).record_meeting_event(
            event.target_id,
            event.kind,
            delivery.now,
            event_key=event.event_key,
            scope=scope_of(delivery.address.organisation_id),
            body_identity=delivery.body_identity,
            organisation_id=delivery.address.organisation_id,
        )
        log.info(
            "webhook.webex",
            kind=event.kind.value,
            outcome=outcome.value,
            meeting_id=event.target_id.split("_I_", 1)[0],
        )
    await _note(request, delivery, outcome)
    return acknowledged(delivery.source)


@router.post(CONTACT_CENTER_PATH + "/{kind}")
async def contact_center(request: Request, delivery: InstallationDelivery) -> Response:
    """Record a task event of the contact-center platform in the path (ADR 0032 point 6).

    A kind without an adapter is a 404, like a platform without a secret.
    """
    return await _record_task_event(request, delivery)


@router.post(WXCC_INBOUND.registered_path)
async def wxcc(request: Request, delivery: AliasDelivery) -> Response:
    """Record a WxCC task event: the alias of ``/contact-center/webex_cc`` (ADR 0032 point 6).

    Kept until the WxCC subscriptions are registered at the new address (ADR 0032 CC-4).
    """
    return await _record_task_event(request, delivery)


@router.post(CONTACT_CENTER_PATH + "/{kind}/{org}")
async def organisation_contact_center(request: Request, delivery: OrganisationDelivery) -> Response:
    """Record a task event of an organisation's own connection (ADR 0032 point 10).

    Verified with that organisation's webhook secret; the task is looked up in its bookings
    only. An unknown kind or organisation, or one without that connection, is a 404.
    """
    return await _record_task_event(request, delivery)


@router.post(CONTACT_CENTER_PATH + "/{kind}/{org}" + MESSAGES_SUFFIX)
async def organisation_messages(request: Request, delivery: MessagesDelivery) -> Response:
    """Record the deliveries of a conversation's messages of an organisation's own connection.

    The platform delivers every message the flow or a staff member sends here (ADR 0123 point 8,
    ADR 0124 point 15), signed with the secret of this address. The body is a participant's words
    or a staff member's: it is stored for the booking whose task it names and never logged.
    """
    inbound = delivery.address.inbound
    event = inbound.chat(delivery.payload, assume_appended=True) if inbound.chat else None
    return await _record_chat(request, delivery, event)


async def _record_chat(
    request: Request, delivery: Delivery[ContactCenterWebhook], event: ChatEvent | None
) -> Response:
    """Read one verified body as a chat event and store it; anything else is acknowledged.

    Only an organisation's address gets here (the installation's has no booking of its own to
    match). The log line carries codes and an outcome, never the text.
    """
    inbound = delivery.address.inbound
    organisation_id = delivery.address.organisation_id
    outcome = EventOutcome.IGNORED
    if event is not None and organisation_id is not None:
        chat: CallChatService = request.app.state.call_chat_service
        outcome = await chat.record(
            event,
            delivery.now,
            provider=inbound.kind,
            source=inbound.source,
            organisation_id=organisation_id,
            event_key=chat_key(event, delivery.payload),
            scope=scope_of(organisation_id),
            body_identity=delivery.body_identity,
        )
        log.info(
            "webhook.chat",
            platform=inbound.kind.value,
            kind=event.kind.value,
            outcome=outcome.value,
        )
    await _note(request, delivery, outcome)
    return acknowledged(delivery.source)


async def _record_task_event(
    request: Request, delivery: Delivery[ContactCenterWebhook]
) -> Response:
    """Parse and record one verified contact-center webhook with its platform's handling.

    The organisation of the address limits the task lookup to that organisation's bookings;
    an address of the installation still finds a task of any organisation.
    """
    inbound = delivery.address.inbound
    event = inbound.parse(delivery.payload)
    if event is None and inbound.chat is not None and delivery.address.organisation_id is not None:
        # A message event of a conversation (ADR 0123 step 7b): the subscription reports them too.
        message = inbound.chat(delivery.payload)
        if message is not None:
            return await _record_chat(request, delivery, message)
    outcome = EventOutcome.IGNORED
    if event is not None:
        outcome = await _service(request).record_task_event(
            event.target_id,
            event.kind,
            delivery.now,
            event.detail,
            event_key=event.event_key,
            scope=scope_of(delivery.address.organisation_id),
            body_identity=delivery.body_identity,
            origin=event.origin,
            task_kind=event.task_kind,
            provider=inbound.kind,
            source=inbound.source,
            organisation_id=delivery.address.organisation_id,
        )
        log.info(
            "webhook.contact_center",
            platform=inbound.kind.value,
            kind=event.kind.value,
            outcome=outcome.value,
            # Whether the event carried a booking reference as its origin, never the value: the
            # operator check G15 of ADR 0121 step 29 reads it (docs/runbook.md).
            origin="reference" if event.origin else "none",
        )
    await _note(request, delivery, outcome)
    return acknowledged(delivery.source)


async def _note(request: Request, delivery: Delivery[Any], outcome: EventOutcome) -> None:
    """Note a verified webhook: tell the delivery ledger, then record it as its platform's latest.

    The ledger is told what came of it (accepted, a duplicate or unknown work, ADR 0124 points 10
    and 12) and the health service notes it as its platform's latest (ADR 0082 point 5). Neither
    ever fails the event.
    """
    await note_outcome(request, key_of(delivery.address), outcome)
    inbound: InboundWebhook = delivery.address.inbound
    health: IntegrationHealthService = request.app.state.health_service
    clock: Clock = request.app.state.clock
    platform: Platform = inbound.platform
    try:
        await health.note_inbound(
            InboundEvent(platform, clock.now(), inbound.event_type(delivery.payload), outcome.value)
        )
    except Exception as exc:  # the event is recorded; its note must not turn into a 500
        log.warning("webhook.note_failed", source=platform.value, error=type(exc).__name__)
