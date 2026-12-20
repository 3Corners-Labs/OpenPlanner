"""A video flow's own choices of the call (ADR 0123 step 12).

A flow revision may carry its own ``join_client``, ``embedded_call_webex_option`` and
``task_kind``; ``None`` is "as the service". They are a video flow's alone, read in one place
(``app.domain.call_client``), and a booking keeps those of the revision it was made under. A
flow's own conversation needs the call page, its own client or its service's.
"""

from dataclasses import replace

import pytest

from app.domain.admin import AdminService
from app.domain.booking import Booking, MeetingRef
from app.domain.call_client import (
    call_page_rule,
    check_flow_task_kind,
    chosen_client,
    newly_embedded,
    other_way_offer,
    redirect_client,
    uses_call_page,
)
from app.domain.call_page import OtherWayOffer
from app.domain.call_service import CallService
from app.domain.calls import ContactCenterTask, RedirectClient
from app.domain.configuration_changes import RuleContext, Usage
from app.domain.configuration_plan import plan_document
from app.domain.contact_center import TaskKind, task_kind_chosen
from app.domain.errors import DomainError, ErrorCode
from app.domain.flow_readiness import ReadinessCheck, ReadinessReason, readiness
from app.domain.flow_resolution import FlowRef
from app.domain.integration import IntegrationService
from app.domain.scheduling import Group, JoinClient, Organisation, ScheduleRule
from app.domain.service_flows import (
    DispatchKind,
    FlowRevision,
)
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeDispatcher, FakeVideo, webex_cc
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.configuration import allow
from tests.support.domain import NOW, TEST_TOKEN_KEY, book, make_group, webex_routing, window
from tests.support.flow_documents import CLOCK, document_json, draft, full, parse, refusals
from tests.support.service_flows import legacy, pool, revision, video_flow

BROWSER_SERVICE = make_group(join_client=JoinClient.BROWSER)
EMBEDDED_SERVICE = make_group(join_client=JoinClient.EMBEDDED)


video = video_flow
"""A complete new video flow that dispatches to the contact center."""


# --- the revision -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "choice",
    [
        {"join_client": JoinClient.EMBEDDED},
        {"embedded_call_webex_option": OtherWayOffer.ALWAYS},
        {"task_kind": TaskKind.FORM},
    ],
)
def test_the_choices_of_the_call_are_a_video_flows_alone(choice: dict[str, object]) -> None:
    [(field, _value)] = choice.items()
    video(**choice)  # a video flow at the contact center may hold each

    for refused in (
        lambda: revision(dispatch=DispatchKind.CONTACT_CENTER, **choice),  # telephone
        lambda: video(interaction_kind=None, handling_action=None, **choice),  # not chosen yet
        lambda: legacy(**choice),  # the wrapper is its service
    ):
        with pytest.raises(DomainError) as error:
            refused()
        assert (error.value.code, error.value.field) == (ErrorCode.INVALID_CONFIGURATION, field)


def test_a_task_kind_of_its_own_needs_the_contact_center() -> None:
    with pytest.raises(DomainError) as error:
        video(dispatch=DispatchKind.OWN_QUEUE, task_kind=TaskKind.FORM)

    assert error.value.field == "task_kind"
    video(dispatch=DispatchKind.OWN_QUEUE, join_client=JoinClient.EMBEDDED)  # the client may


# --- the one reader -----------------------------------------------------------------------


def test_a_flows_embedded_overrides_a_browser_service_and_the_reverse() -> None:
    own_page = video(join_client=JoinClient.EMBEDDED)
    redirect = video(join_client=JoinClient.BROWSER)

    assert uses_call_page(BROWSER_SERVICE, own_page, platform_enabled=True)
    assert not uses_call_page(EMBEDDED_SERVICE, redirect, platform_enabled=True)
    assert not uses_call_page(BROWSER_SERVICE, own_page, platform_enabled=False)  # kill switch
    rule = call_page_rule(lambda: True)
    assert rule(BROWSER_SERVICE, own_page)
    assert not rule(EMBEDDED_SERVICE, redirect)
    assert rule(EMBEDDED_SERVICE)  # the question about the service alone


def test_as_the_service_follows_the_service() -> None:
    same = video()

    assert chosen_client(EMBEDDED_SERVICE, same) is JoinClient.EMBEDDED
    assert chosen_client(BROWSER_SERVICE, same) is JoinClient.BROWSER
    assert chosen_client(BROWSER_SERVICE, None) is JoinClient.BROWSER
    choice = make_group(join_client=JoinClient.CHOICE)
    assert redirect_client(choice, same) is RedirectClient.CHOICE
    assert redirect_client(choice, video(join_client=JoinClient.BROWSER)) is RedirectClient.BROWSER


def test_the_flows_option_goes_first_then_the_services_then_the_organisations() -> None:
    service = make_group(embedded_call_webex_option=OtherWayOffer.ON_FAILURE)
    own = video(embedded_call_webex_option=OtherWayOffer.ALWAYS)

    assert other_way_offer(service, "hidden", own) is OtherWayOffer.ALWAYS
    assert other_way_offer(service, "hidden", video()) is OtherWayOffer.ON_FAILURE
    assert other_way_offer(make_group(), "always", video()) is OtherWayOffer.ALWAYS


def test_the_task_kind_is_the_flows_else_the_routings() -> None:
    assert task_kind_chosen(TaskKind.FORM, TaskKind.CONVERSATION) is TaskKind.CONVERSATION
    assert task_kind_chosen(TaskKind.CONVERSATION, TaskKind.FORM) is TaskKind.FORM
    assert task_kind_chosen(TaskKind.CONVERSATION, None) is TaskKind.CONVERSATION


def test_embedded_is_new_only_when_what_is_held_is_not_embedded() -> None:
    assert newly_embedded(JoinClient.EMBEDDED, None)
    assert newly_embedded(JoinClient.EMBEDDED, JoinClient.BROWSER)
    assert not newly_embedded(JoinClient.EMBEDDED, JoinClient.EMBEDDED)
    assert not newly_embedded(JoinClient.BROWSER, None)
    assert not newly_embedded(None, None)


def test_a_flows_conversation_needs_the_call_page_its_own_or_its_services() -> None:
    conversation = video(task_kind=TaskKind.CONVERSATION)

    check_flow_task_kind(JoinClient.EMBEDDED, conversation)
    check_flow_task_kind(JoinClient.BROWSER, replace(conversation, join_client=JoinClient.EMBEDDED))
    check_flow_task_kind(JoinClient.BROWSER, video(task_kind=TaskKind.FORM))
    for service, flow in (
        (JoinClient.BROWSER, conversation),
        (JoinClient.EMBEDDED, replace(conversation, join_client=JoinClient.CHOICE)),
    ):
        with pytest.raises(DomainError) as error:
            check_flow_task_kind(service, flow)
        assert (error.value.code, error.value.field) == (
            ErrorCode.INVALID_CONFIGURATION,
            "task_kind",
        )


# --- readiness ----------------------------------------------------------------------------


def _dispatch_reason(
    rev: FlowRevision, service: JoinClient, routing_kind: TaskKind = TaskKind.CONVERSATION
) -> ReadinessReason | None:
    carrier = webex_routing().descriptor.capabilities
    items = readiness(
        rev,
        pool(),
        offered_subjects=(),
        carrier=carrier,
        own_queue=False,
        video_host=True,
        service_client=service,
        routing_kind=routing_kind,
    )
    return next(i for i in items if i.code is ReadinessCheck.DISPATCH).reason


def test_readiness_names_a_conversation_without_the_call_page() -> None:
    conversation = video(task_kind=TaskKind.CONVERSATION)

    assert _dispatch_reason(conversation, JoinClient.BROWSER) is (
        ReadinessReason.CONVERSATION_WITHOUT_CALL_PAGE
    )
    assert _dispatch_reason(conversation, JoinClient.EMBEDDED) is None
    assert (
        _dispatch_reason(replace(conversation, join_client=JoinClient.EMBEDDED), JoinClient.BROWSER)
        is None
    )


def test_readiness_refuses_a_task_kind_the_contact_center_is_not_set_up_for() -> None:
    """The channel, address and entry flow are the service's kind's (ADR 0132)."""
    own = video(join_client=JoinClient.EMBEDDED, task_kind=TaskKind.CONVERSATION)

    assert _dispatch_reason(own, JoinClient.BROWSER, TaskKind.FORM) is (
        ReadinessReason.TASK_KIND_NOT_SET_UP
    )
    assert _dispatch_reason(own, JoinClient.BROWSER, TaskKind.CONVERSATION) is None
    assert (
        _dispatch_reason(video(task_kind=TaskKind.FORM), JoinClient.EMBEDDED, TaskKind.FORM) is None
    )
    assert _dispatch_reason(video(), JoinClient.BROWSER, TaskKind.FORM) is None  # as the service


def test_readiness_names_a_task_kind_the_platform_cannot_take() -> None:
    carrier = replace(webex_routing().descriptor.capabilities, task_kinds=frozenset())
    items = readiness(
        video(task_kind=TaskKind.FORM),
        pool(),
        offered_subjects=(),
        carrier=carrier,
        own_queue=False,
        video_host=True,
    )

    dispatch = next(i for i in items if i.code is ReadinessCheck.DISPATCH)
    assert dispatch.reason is ReadinessReason.TASK_KIND_NOT_CARRIED


# --- a booking keeps its revision's choices -----------------------------------------------


async def _booked(group: Group, *revisions: FlowRevision) -> tuple[InMemoryUnitOfWork, Booking]:
    """Return a world with the revisions of flow 60 stored and a booking on revision 1."""
    state = State()
    state.organisations[1] = Organisation(1, "Demo", "demo", default_locale="en")
    state.groups[1] = group
    state.rules[1] = [ScheduleRule(weekday=0, window=window(capacity=1))]
    for rev in revisions:
        state.flow_revisions[(60, rev.revision)] = replace(rev, flow_id=60, published_at=NOW)
    uow = InMemoryUnitOfWork(state)
    receipt = await book(BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0))
    booking = replace(
        receipt.booking,
        meeting=MeetingRef("m-1", "https://site.webex.com/m"),
        flow=FlowRef(60, 1),
    )
    uow.state.bookings[booking.id or 0] = booking
    return uow, booking


def _calls(
    uow: InMemoryUnitOfWork, video_fake: FakeVideo, dispatcher: FakeDispatcher
) -> CallService:
    clock = FixedClock(NOW)

    def opening(locale: str | None, task: ContactCenterTask) -> str:
        return f"{task.reference}"

    return CallService(
        uow,
        IntegrationService(uow, clock, AdminService(uow, clock)),
        video_fake,
        webex_cc(dispatcher),
        lambda b, g: "label",
        opening=opening,
        uses_page=call_page_rule(lambda: True),
    )


SERVICE = make_group(
    id=1,
    organisation_id=1,
    slug="balie",
    join_client=JoinClient.BROWSER,
    video_host_email="host@example.nl",
    contact_center=webex_routing("openplanner@example.biz", "openplanner-video"),
)


async def test_a_request_keeps_the_task_kind_of_its_revision_after_a_new_one_changes_it() -> None:
    first = video(join_client=JoinClient.EMBEDDED, task_kind=TaskKind.CONVERSATION)
    second = replace(first, revision=2, task_kind=TaskKind.FORM)
    uow, booking = await _booked(SERVICE, first, second)
    dispatcher = FakeDispatcher()
    calls = _calls(uow, FakeVideo(), dispatcher)

    await calls.ensure_task(booking, SERVICE)  # made under revision 1, revision 2 is current
    later = replace(booking, id=None, contact_center_task=None, flow=FlowRef(60, 2))
    assert (await calls.task_for(later, SERVICE)).task_kind is TaskKind.FORM

    assert dispatcher.kinds == [TaskKind.CONVERSATION]  # the service's routing makes forms


async def test_a_flow_that_redirects_makes_a_form_of_its_services_conversation() -> None:
    service = replace(
        SERVICE,
        join_client=JoinClient.EMBEDDED,
        contact_center=webex_routing(
            "openplanner@example.biz", "openplanner-chat", task_kind=TaskKind.CONVERSATION
        ),
    )
    uow, booking = await _booked(service, video(join_client=JoinClient.BROWSER))

    task = await _calls(uow, FakeVideo(), FakeDispatcher()).task_for(booking, service)

    assert task.task_kind is TaskKind.FORM


async def test_the_meeting_of_a_flow_that_uses_the_call_page_has_no_platform_chat() -> None:
    uow, booking = await _booked(SERVICE, video(join_client=JoinClient.EMBEDDED))
    fake = FakeVideo()

    await _calls(uow, fake, FakeDispatcher()).ensure_meeting(
        replace(booking, meeting=None), SERVICE
    )

    [request] = fake.created
    assert not request.chat_enabled


# --- the import -------------------------------------------------------------------------------

VIDEO_DRAFT = {"interaction_kind": "video", "handling_action": "open_video"}
AT_THE_CONTACT_CENTER = {
    **VIDEO_DRAFT,
    "dispatch": "contact_center",
    "completion": "provider_event",
}


def _import(
    changes: dict[str, object], **settings: object
) -> list[tuple[str, ErrorCode, str | None]]:
    """Plan the round-trip document with ``changes`` on the draft of ``advies``."""
    data = document_json()
    draft(data).update(changes)
    planned = plan_document(
        parse(data),
        full(),
        usage=Usage(),
        may_change=allow,
        context=RuleContext(now=CLOCK, settings=settings),
        settings_version=1,
    )
    return [(field, code, name) for field, code, name in refusals(planned)]


DRAFT_PATH = "organisations[acme].groups[balie].flows[advies].revisions[3]"


def test_the_import_refuses_what_the_flow_editor_refuses() -> None:
    switch_on = {"embedded_call_enabled": True}
    embedded = {**VIDEO_DRAFT, "join_client": "embedded"}
    conversation = {**AT_THE_CONTACT_CENTER, "task_kind": "conversation"}
    refused = ErrorCode.INVALID_CONFIGURATION

    assert _import(embedded) == [(DRAFT_PATH, refused, "join_client")]  # the switch is off
    assert _import(embedded, **switch_on) == []
    assert _import(conversation) == [(DRAFT_PATH, refused, "task_kind")]
    assert _import({**conversation, "join_client": "embedded"}, **switch_on) == []
    assert _import({"task_kind": "form"}) == [(DRAFT_PATH, refused, "task_kind")]  # telephone


def test_the_import_takes_an_option_of_its_own_and_refuses_an_unknown_kind() -> None:
    assert _import({**VIDEO_DRAFT, "embedded_call_webex_option": "always"}) == []
    data = document_json()
    draft(data).update({**AT_THE_CONTACT_CENTER, "task_kind": "chat"})

    with pytest.raises(DomainError) as error:
        parse(data)

    assert error.value.code is ErrorCode.INVALID_CONFIGURATION
