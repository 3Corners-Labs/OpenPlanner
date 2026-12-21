"""Inbound Webex and WxCC webhooks: signature checks and mapping to call events.

Signatures are checked over the raw body before anything is parsed (docs/webhooks.md):

- WxCC: ``X-WebexCC-Signature`` is hex HMAC-SHA256 of the body with the subscription secret;
  ``X-WebExCC-Timestamp`` must equal the body's ``comciscotimestamp`` and lie within 300 s.
- Webex: ``X-Spark-Signature`` is hex HMAC-SHA1 of the body with the webhook secret. Webex
  sends no signed event time, so there is no time window. Instead every event gets an
  ``event_key`` (a digest of resource, event, ``data.id`` and the join/leave time) that the
  domain remembers: a replayed or redelivered event is recorded once. Counts are capped at zero.

Only ids, event types, the host flag and failure reasons are read; participant names and
email addresses in the payloads are ignored.
"""

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any, Protocol

from pydantic import SecretStr

from app.adapters.wxcc import task_kind_of
from app.adapters.wxcc_chat import parse_wxcc_chat
from app.config import Settings
from app.domain.booking import booking_id_of
from app.domain.call_chat import ChatEvent
from app.domain.calls import EventKind
from app.domain.connection_health import Platform
from app.domain.contact_center import ContactCenterKind, TaskKind
from app.domain.inbound_gate import Refusal

MAX_SKEW = timedelta(seconds=300)

WXCC_EVENTS: dict[str, EventKind] = {
    "task:new": EventKind.TASK_CREATED,
    "task:connected": EventKind.TASK_CONNECTED,
    "task:ended": EventKind.TASK_ENDED,
    "task:failed": EventKind.TASK_FAILED,
}
"""WxCC event types OpenPlanner acts on. A booking's ``task:new`` is already recorded at
dispatch and ignored by the domain; the group check's probe work item needs it (ADR 0082)."""


@dataclass(frozen=True)
class ParsedEvent:
    """A verified webhook reduced to what OpenPlanner needs."""

    target_id: str
    kind: EventKind
    detail: str = ""
    event_key: str = ""
    """Identifies one delivery's event for deduplication; empty when there is nothing to key on."""
    origin: str = field(default="", repr=False)
    """The booking reference OpenPlanner sent as the task's origin, if the event carries one:
    matches a late task to its attempt (ADR 0121 step 6b). Anything else in the origin (the name
    beside it, or a caller's address on a task OpenPlanner did not make) is never kept."""
    task_kind: TaskKind | None = None
    """The task's kind as the event names it (``channelType``), ``None`` when it does not: a
    late task of the other kind is never attached (ADR 0123 point 8)."""


def event_body(payload: dict[str, Any]) -> bytes:
    """Serialise an outgoing test or simulated event exactly as it is signed."""
    return json.dumps(payload, separators=(",", ":")).encode()


def sign_webex(body: bytes, secret: str) -> dict[str, str]:
    """Return the headers Webex sends with ``body`` (self-test and simulator)."""
    return {"X-Spark-Signature": hmac.new(secret.encode(), body, hashlib.sha1).hexdigest()}  # noqa: S324 - Webex's scheme


def sign_wxcc(body: bytes, secret: str, stamp_ms: int) -> dict[str, str]:
    """Return the headers WxCC sends with ``body``; ``stamp_ms`` is its ``comciscotimestamp``."""
    return {
        "X-WebexCC-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest(),
        "X-WebexCC-Timestamp": str(stamp_ms),
    }


def check_webex(
    body: bytes, headers: Mapping[str, str], secret: str, now: datetime
) -> Refusal | None:
    """Check a Webex webhook: ``X-Spark-Signature`` is the HMAC-SHA1 of ``body`` under ``secret``.

    Webex signs no time, so ``now`` is unused; the comparison is constant-time.

    Returns:
        ``None`` when authentic, else ``Refusal.SIGNATURE``.
    """
    signature = headers.get("x-spark-signature")
    if not signature:
        return Refusal.SIGNATURE
    expected = hmac.new(secret.encode(), body, hashlib.sha1).hexdigest()  # noqa: S324 - Webex's scheme
    if hmac.compare_digest(expected, signature.strip().lower()):
        return None
    return Refusal.SIGNATURE


def check_wxcc(
    body: bytes, signature: str | None, timestamp: str | None, secret: str, now: datetime
) -> Refusal | None:
    """Check a WxCC webhook: authentic and untampered first, then recent.

    The signature is compared first, in constant time; only a body that verifies has its time
    looked at. A body that is not a JSON object, or whose ``comciscotimestamp`` differs from the
    header, is never authentic.

    Returns:
        ``None`` when the webhook is good, ``Refusal.SIGNATURE`` when it is not authentic or
        the time claims do not match, ``Refusal.STALE`` when it is authentic but more than
        ``MAX_SKEW`` from ``now``.
    """
    if not signature or not timestamp:
        return Refusal.SIGNATURE
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip().lower()):
        return Refusal.SIGNATURE
    try:
        payload = json.loads(body)
        sent_ms = int(timestamp)
    except (ValueError, TypeError):
        return Refusal.SIGNATURE
    if not isinstance(payload, dict) or str(payload.get("comciscotimestamp")) != timestamp:
        return Refusal.SIGNATURE
    try:
        sent = datetime.fromtimestamp(sent_ms / 1000, tz=now.tzinfo)
    except (OverflowError, OSError, ValueError):
        return Refusal.SIGNATURE
    return None if abs(now - sent) <= MAX_SKEW else Refusal.STALE


def parse_webex(payload: dict[str, Any]) -> ParsedEvent | None:
    """Map a Webex ``meetings`` or ``meetingParticipants`` event; ``None`` if irrelevant."""
    resource, event = payload.get("resource"), payload.get("event")
    data = payload.get("data")
    if not isinstance(data, dict):
        return None
    if resource == "meetings" and event in ("started", "ended"):
        meeting_id = data.get("meetingSeriesId") or data.get("id")
        kind = EventKind.MEETING_STARTED if event == "started" else EventKind.MEETING_ENDED
    elif resource == "meetingParticipants" and event in ("joined", "left"):
        meeting_id = data.get("meetingId")
        if event == "left":
            kind = EventKind.PARTICIPANT_LEFT
        elif data.get("host") is True or data.get("coHost") is True:
            kind = EventKind.HOST_JOINED
        else:
            kind = EventKind.GUEST_JOINED
    else:
        return None
    if not isinstance(meeting_id, str):
        return None
    return ParsedEvent(meeting_id, kind, event_key=_webex_key(str(resource), str(event), data))


def _webex_key(resource: str, event: str, data: dict[str, Any]) -> str:
    """Return a digest identifying one Webex event, or ``""`` without ``data.id``.

    A participant keeps its ``data.id`` when leaving and rejoining, so the join and leave
    times are part of the key; a replay of the same signed body gives the same key. Only ids
    and times go in, never names or addresses, and the digest is all that is stored.
    """
    event_id = data.get("id")
    if not isinstance(event_id, str):
        return ""
    parts = (
        resource,
        event,
        event_id,
        str(data.get("joinedTime", "")),
        str(data.get("leftTime", "")),
    )
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def parse_wxcc(payload: dict[str, Any]) -> ParsedEvent | None:
    """Map a WxCC task event; ``None`` if OpenPlanner does not act on it."""
    kind = WXCC_EVENTS.get(str(payload.get("type")))
    data = payload.get("data")
    if kind is None or not isinstance(data, dict):
        return None
    task_id = data.get("taskId")
    reason = data.get("reason") if kind is EventKind.TASK_FAILED else ""
    if not isinstance(task_id, str):
        return None
    key = _wxcc_key(payload, task_id)
    return ParsedEvent(
        task_id,
        kind,
        str(reason or "")[:128],
        event_key=key,
        origin=_origin(data),
        task_kind=task_kind_of(data.get("channelType")),
    )


def _origin(data: dict[str, Any]) -> str:
    """Return the origin of a task event: ``origin``, ``origin.address`` or the older ``origin.id``.

    Only the address is read: Create Task sends the reference as the address with the first name
    beside it, and the name is personal data that OpenPlanner never takes back. A task the
    client's contact center made itself may carry a caller's address or number as its origin;
    anything that is not a booking reference is dropped here, so it is never held.
    """
    found = data.get("origin")
    if isinstance(found, dict):
        found = found.get("address") or found.get("id")
    if not isinstance(found, str) or booking_id_of(found) is None:
        return ""
    return found


def _wxcc_key(payload: dict[str, Any], task_id: str) -> str:
    """Return a digest identifying one WxCC event (ADR 0082 point 5), or ``""``.

    A WxCC event is a CloudEvent with an ``id`` of its own; a redelivery or replay of the same
    signed body carries the same id. The type and task go in too, so an id reused across event
    types never hides one. Without an id there is no key: a time field could be the task's own
    and would hide a real second event (a second ``task:connected`` after a transfer). Only
    ids and types go in, and the digest is all that is stored.
    """
    event_id = payload.get("id")
    if not isinstance(event_id, str) or not event_id:
        return ""
    parts = ("wxcc", str(payload.get("type")), task_id, event_id)
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


@dataclass(frozen=True)
class InboundWebhook:
    """How one platform's webhooks are checked and read: the one record every address has.

    The gate (``app.web.webhook_gate``, ADR 0124) and the routes work with this shape only, for
    the video platform (``WEBEX_INBOUND``) and the contact-center platforms
    (``ContactCenterWebhook``) alike.

    Attributes:
        platform: The connection whose latest inbound event the webhook is noted as.
        source: Short code for logs, security events, rate-limit buckets and the event keys that
            recognise a replay (``wxcc`` stays the code of Webex Contact Center, so the keys
            stored before ADR 0032 keep matching).
        secret: Reads the webhook secret from the settings; without it the endpoint does not
            exist.
        previous: Reads the previous value of that secret from the settings, or ``None`` outside
            a rotation of the installation's own secret (ADR 0124 point 8); it verifies for the
            overlap after the application first saw the current secret.
        verify: ``(body, headers, secret, now)`` → ``None`` when authentic, untampered and within
            300 s, else ``Refusal.SIGNATURE`` or ``Refusal.STALE`` (ADR 0124 point 2).
        parse: The verified JSON object → the event, or ``None`` when OpenPlanner ignores it.
        event_type: The verified JSON object → its event type, codes only, for the note.
    """

    platform: Platform
    source: str
    secret: Callable[[Settings], SecretStr | None]
    previous: Callable[[Settings], SecretStr | None]
    verify: Callable[[bytes, Mapping[str, str], str, datetime], Refusal | None]
    parse: Callable[[dict[str, Any]], ParsedEvent | None]
    event_type: Callable[[dict[str, Any]], str]


class ChatReader(Protocol):
    """Reads a platform's message event of a conversation task (ADR 0123 step 7b)."""

    def __call__(
        self, payload: dict[str, Any], *, assume_appended: bool = False
    ) -> ChatEvent | None:
        """Return the chat event of the verified ``payload``, or ``None`` when it is none.

        ``assume_appended``: the body came to the address that carries appended messages only.
        """
        ...


@dataclass(frozen=True)
class ContactCenterWebhook(InboundWebhook):
    """A contact-center platform's webhooks (ADR 0032 point 6): the record and its addresses.

    The route ``/webhooks/contact-center/{kind}`` is the same for every platform; what differs
    is here, defined by the platform's adapter and listed in ``contact_centers.INBOUND``.

    Attributes:
        kind: The platform.
        alias: An older address that still works and where OpenPlanner still registers, until
            the subscriptions move (CC-4); ``None`` for a platform without one.
        chat: Reads the platform's message events of a conversation task (ADR 0123 step 7b);
            ``None`` for a platform that has no conversation task.
    """

    kind: ContactCenterKind
    alias: str | None = None
    chat: ChatReader | None = None

    def messages_path(self, organisation: str) -> str:
        """Return the address of an organisation's message deliveries (ADR 0124 point 15)."""
        return f"{self.organisation_path(organisation)}{MESSAGES_SUFFIX}"

    def messages_url(self, base: str, organisation: str) -> str:
        """Return an organisation's message address at ``base`` (``Settings.webhook_base``)."""
        return f"{base}{self.messages_path(organisation)}"

    @property
    def path(self) -> str:
        """Return the platform's address: ``/webhooks/contact-center/{kind}``."""
        return f"{CONTACT_CENTER_PATH}/{self.kind.value}"

    @property
    def registered_path(self) -> str:
        """Return where OpenPlanner registers its subscription: the alias while there is one."""
        return self.alias or self.path

    def organisation_url(self, base: str, organisation: str) -> str:
        """Return an organisation's own address at ``base`` (``Settings.webhook_base``)."""
        return f"{base}{self.organisation_path(organisation)}"

    def organisation_path(self, organisation: str) -> str:
        """Return an organisation's own address (ADR 0032 point 10): ``{path}/{organisation}``."""
        return f"{self.path}/{organisation}"

    @property
    def paths(self) -> tuple[str, ...]:
        """Return every address that is OpenPlanner's for this platform."""
        return (self.path,) if self.alias is None else (self.path, self.alias)


WEBEX_PATH = "/webhooks/webex"
"""The address of the video platform's webhooks."""

SOURCE_HEADER = "x-openplanner-source"
"""The header a verified test event is answered with: the address the application saw the call
come from (ADR 0124 point 11). Only the holder of the secret gets it, and it is its own address."""

SELFTEST_PREFIX = "openplanner-selftest-"
"""The start of the id of every test event OpenPlanner sends itself (``webhook_selftest``)."""


def webex_organisation_path(organisation: str) -> str:
    """Return an organisation's own address for the video platform (ADR 0131 point 7)."""
    return f"{WEBEX_PATH}/{organisation}"


def is_self_test(inbound: InboundWebhook, payload: dict[str, Any]) -> bool:
    """Whether a verified body is one of OpenPlanner's own test events (ADR 0131 point 11).

    Read from the event's target, the meeting or the task its platform names: a test event
    names one that starts with ``SELFTEST_PREFIX``, which no meeting or task has. A message
    event of a conversation (the message address, ADR 0123 step 7d) is read for its task.
    """
    event = inbound.parse(payload)
    target = event.target_id if event is not None else ""
    if event is None and isinstance(inbound, ContactCenterWebhook) and inbound.chat is not None:
        message = inbound.chat(payload, assume_appended=True)
        target = message.task_id if message is not None else ""
    return target.startswith(SELFTEST_PREFIX)


CONTACT_CENTER_PATH = "/webhooks/contact-center"
"""The prefix of every contact-center platform's webhook address (ADR 0032 point 6)."""

MESSAGES_SUFFIX = "/messages"
"""What follows an organisation's address for the deliveries of a conversation's messages: the
address the administrator pastes into the platform's console, with a secret of its own (ADR 0124
point 15)."""


def _verify_wxcc_headers(
    body: bytes, headers: Mapping[str, str], secret: str, now: datetime
) -> Refusal | None:
    """Check a WxCC webhook by its ``X-WebexCC-Signature`` and ``X-WebexCC-Timestamp``."""
    return check_wxcc(
        body,
        headers.get("x-webexcc-signature"),
        headers.get("x-webexcc-timestamp"),
        secret,
        now,
    )


def _wxcc_type(payload: dict[str, Any]) -> str:
    """Return a WxCC event's type (codes only, capped)."""
    return str(payload.get("type", ""))[:64]


def _wxcc_secret(settings: Settings) -> SecretStr | None:
    """Return the WxCC subscription secret (``WXCC_WEBHOOK_SECRET``)."""
    return settings.wxcc_webhook_secret


def _wxcc_previous(settings: Settings) -> SecretStr | None:
    """Return the WxCC subscription secret before a rotation (``WXCC_WEBHOOK_SECRET_PREVIOUS``)."""
    return settings.wxcc_webhook_secret_previous


WXCC_INBOUND = ContactCenterWebhook(
    kind=ContactCenterKind.WEBEX_CC,
    platform=Platform.WXCC,
    source="wxcc",
    secret=_wxcc_secret,
    previous=_wxcc_previous,
    verify=_verify_wxcc_headers,
    parse=parse_wxcc,
    event_type=_wxcc_type,
    alias="/webhooks/wxcc",
    chat=parse_wxcc_chat,
)
"""Webex Contact Center's webhooks: ``/webhooks/contact-center/webex_cc`` and ``/webhooks/wxcc``."""


def _no_secret(settings: Settings) -> SecretStr | None:
    """Return nothing: the message address has a secret per connection, never the installation's."""
    return None


def _no_event(payload: dict[str, Any]) -> ParsedEvent | None:
    """Read no task event: the message address carries chat events only (``chat``)."""
    return None


WXCC_MESSAGES = replace(
    WXCC_INBOUND,
    alias=None,
    secret=_no_secret,
    previous=_no_secret,
    parse=_no_event,
)
"""The deliveries of a conversation's messages (kept as a ``ContactCenterWebhook``: the gate's
``Address`` takes ``verify``, ``secret``, ``previous``, ``parse`` and ``event_type`` of one record,
so a smaller shape would need a second ``Address`` and a second path through the gate for the
sake of three stubs; the unused hooks are ``_no_secret`` and ``_no_event``):
``/webhooks/contact-center/webex_cc/{org}/messages``
(ADR 0124 point 15). The signature is WxCC's own, as for the events; the secret is the connection's
message secret. It exists only per organisation and reads chat events, never task events."""


WEBEX_ADDRESSES = re.compile(r"/webhooks/webex(/[^/]+)?")
"""Every address OpenPlanner has for the video platform: the installation's (``WEBEX_PATH``)
and each organisation's (``webex_organisation_path``, ADR 0131 point 7). A registration at one of
them is OpenPlanner's, whatever scope lists it; ``app.adapters.registrations`` never deletes one
of another scope's. A literal pattern (ASVS V1.2.9); a test checks that every address the builders
make matches it."""

CONTACT_CENTER_ADDRESSES = re.compile(r"/webhooks/(wxcc|contact-center/[^/]+(/[^/]+){0,2})")
"""Every address OpenPlanner has for a contact-center platform: the installation's
(``ContactCenterWebhook.path``) and its alias, each organisation's (``organisation_path``) and its
message deliveries (``messages_path``; ADR 0032, 0124 point 15)."""


def _webex_type(payload: dict[str, Any]) -> str:
    """Return a Webex event's type as ``resource:event`` (codes only, capped)."""
    return f"{payload.get('resource', '')}:{payload.get('event', '')}"[:64]


def _webex_secret(settings: Settings) -> SecretStr | None:
    """Return the Webex webhook secret (``WEBEX_WEBHOOK_SECRET``)."""
    return settings.webex_webhook_secret


def _webex_previous(settings: Settings) -> SecretStr | None:
    """Return the Webex webhook secret before a rotation (``WEBEX_WEBHOOK_SECRET_PREVIOUS``)."""
    return settings.webex_webhook_secret_previous


WEBEX_INBOUND = InboundWebhook(
    platform=Platform.WEBEX,
    source="webex",
    secret=_webex_secret,
    previous=_webex_previous,
    verify=check_webex,
    parse=parse_webex,
    event_type=_webex_type,
)
"""The video platform's webhooks: ``/webhooks/webex``."""
