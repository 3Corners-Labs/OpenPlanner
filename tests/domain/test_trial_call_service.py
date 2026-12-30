"""Opening, joining and deleting a trial call (ADR 0071)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.booking import BookingStatus, MeetingRef
from app.domain.call_client import call_page_rule
from app.domain.calls import EventKind
from app.domain.errors import DomainError
from app.domain.integration import IntegrationService
from app.domain.job_plan import JobType
from app.domain.participant_links import PublicRef
from app.domain.ports import IntegrationError
from app.domain.scheduling import JoinClient, ScheduleRule
from app.domain.services import BookingService
from app.domain.trial_account import TrialAccount
from app.domain.trial_call import TrialState
from app.domain.trial_call_service import TrialCallService
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeOrganisationDispatchers, FakeVideo
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW, SLOT_0900, TEST_TOKEN_KEY, book, make_group, window

HOST = "host@example.nl"


class Setup:
    """A group with video, a booking at Monday 09:00 and the trial call service."""

    def __init__(self, **group: object) -> None:
        state = State()
        state.groups[1] = make_group(id=1, slug="balie", video_host_email=HOST, **group)
        state.rules[1] = [ScheduleRule(weekday=0, window=window(capacity=1))]
        self.uow = InMemoryUnitOfWork(state)
        self.clock = FixedClock(NOW)
        self.video = FakeVideo()
        integration = IntegrationService(self.uow, self.clock, AdminService(self.uow, self.clock))
        self.integration = integration
        self.service = TrialCallService(self.uow, self.video, integration, self.clock)
        self.token = ""
        self.booking_id = 0

    async def booked(self) -> "Setup":
        receipt = await book(
            BookingService(self.uow, self.clock, TEST_TOKEN_KEY, treatment_buffer=0)
        )
        self.token = receipt.management_token
        self.booking_id = receipt.booking.id or 0
        return self

    def events(self) -> list[EventKind]:
        return [e.kind for e in self.uow.state.booking_events.get(self.booking_id, [])]

    def jobs(self) -> list[JobType]:
        return [j.type for j in self.uow.state.jobs[self.booking_id]]


@pytest.fixture
async def setup() -> Setup:
    return await Setup().booked()


async def test_opening_schedules_a_meeting_the_participant_can_enter_alone(setup: Setup) -> None:
    view = await setup.service.open(setup.token)

    assert view.state is TrialState.ACTIVE
    assert view.expires_at == NOW + timedelta(minutes=30)
    assert view.calls_left == 2
    request = setup.video.created[0]
    assert (request.title, request.host_email) == ("Proefgesprek Balie", HOST)
    assert request.join_before_host is True
    stored = setup.uow.state.bookings[setup.booking_id]
    assert stored.trial is not None
    assert stored.trial.meeting.id == "meeting-1"
    assert stored.trial_count == 1
    assert setup.events() == [EventKind.TRIAL_CREATED]


async def test_a_delete_job_is_planned_after_the_trial_call_closes(setup: Setup) -> None:
    await setup.service.open(setup.token)

    deletes = [
        j for j in setup.uow.state.jobs[setup.booking_id] if j.type is JobType.DELETE_TRIAL_CALL
    ]
    assert [j.run_at for j in deletes] == [NOW + timedelta(minutes=35)]
    # Pinned to the trial it belongs to (its closing time), never to the appointment's start.
    assert deletes[0].pinned_start == NOW + timedelta(minutes=30)


async def test_opening_again_reuses_the_open_trial_call(setup: Setup) -> None:
    await setup.service.open(setup.token)
    again = await setup.service.open(setup.token)

    assert again.state is TrialState.ACTIVE
    assert len(setup.video.created) == 1
    assert setup.uow.state.bookings[setup.booking_id].trial_count == 1


async def test_the_link_is_followed_only_while_the_trial_call_is_open(setup: Setup) -> None:
    await setup.service.open(setup.token)

    assert await setup.service.join_link(setup.token) == "https://site.webex.com/m/1?launchApp=true"
    setup.clock.advance(timedelta(minutes=31))
    assert await setup.service.join_link(setup.token) is None
    assert setup.events() == [EventKind.TRIAL_CREATED, EventKind.TRIAL_JOINED]


async def test_a_closed_trial_call_can_be_opened_again_until_the_limit(setup: Setup) -> None:
    for _ in range(3):
        await setup.service.open(setup.token)
        setup.clock.advance(timedelta(minutes=31))

    view = await setup.service.open(setup.token)

    assert view.state is TrialState.LIMIT_REACHED
    assert len(setup.video.created) == 3
    assert view.calls_left == 0


async def test_a_refusal_by_webex_is_recorded_with_its_reason_and_does_not_count(
    setup: Setup,
) -> None:
    setup.video.error = IntegrationError(
        "rejected_400", retryable=False, reason="no join before host"
    )

    view = await setup.service.open(setup.token)

    assert view.failed is True
    assert view.state is TrialState.AVAILABLE
    assert setup.uow.state.bookings[setup.booking_id].trial_count == 0
    event = setup.uow.state.booking_events[setup.booking_id][0]
    assert (event.kind, event.detail, event.message) == (
        EventKind.TRIAL_FAILED,
        "rejected_400",
        "no join before host",
    )


async def test_without_video_or_with_the_switch_off_nothing_is_offered() -> None:
    off = await Setup(trial_call_enabled=False).booked()
    no_video = await Setup().booked()
    no_video.service = TrialCallService(
        no_video.uow,
        None,
        IntegrationService(
            no_video.uow, no_video.clock, AdminService(no_video.uow, no_video.clock)
        ),
        no_video.clock,
    )

    assert (await off.service.open(off.token)).state is TrialState.OFF
    assert (await no_video.service.open(no_video.token)).state is TrialState.OFF
    assert off.video.created == []


async def test_a_cancelled_booking_has_no_trial_call(setup: Setup) -> None:
    await BookingService(setup.uow, setup.clock, TEST_TOKEN_KEY, treatment_buffer=0).cancel(
        setup.token
    )

    view = await setup.service.open(setup.token)

    assert view.state is TrialState.INACTIVE
    assert setup.video.created == []


async def test_after_the_start_there_is_no_trial_call(setup: Setup) -> None:
    setup.clock.advance(SLOT_0900 - NOW)

    assert (await setup.service.open(setup.token)).state is TrialState.TOO_LATE


async def test_an_unknown_token_is_not_found(setup: Setup) -> None:
    for call in (setup.service.view, setup.service.open, setup.service.join_link):
        with pytest.raises(DomainError, match="booking_not_found"):
            await call("unknown")


async def test_a_trial_call_lost_in_a_race_deletes_its_own_meeting(setup: Setup) -> None:
    """Two requests open at once: the second finds the first stored and removes its meeting."""
    original = setup.video.create_meeting
    raced = False

    async def racing(request):  # type: ignore[no-untyped-def]
        nonlocal raced
        ref = await original(request)
        if not raced:
            raced = True
            await setup.service.open(setup.token)  # the other request stores its own meeting
        return ref

    setup.video.create_meeting = racing  # type: ignore[method-assign]

    view = await setup.service.open(setup.token)

    assert view.state is TrialState.ACTIVE
    assert setup.uow.state.bookings[setup.booking_id].trial_count == 1
    assert len(setup.video.deleted) == 1


async def test_cancelling_plans_the_removal_of_the_trial_meeting(setup: Setup) -> None:
    await setup.service.open(setup.token)

    cancelled = await BookingService(
        setup.uow, setup.clock, TEST_TOKEN_KEY, treatment_buffer=0
    ).cancel(setup.token)

    assert cancelled.status is BookingStatus.CANCELLED
    assert JobType.DELETE_TRIAL_CALL in setup.jobs()


async def test_a_group_that_keeps_webexs_choice_gets_the_meeting_link_unchanged() -> None:
    setup = await Setup(join_client=JoinClient.CHOICE).booked()
    await setup.service.open(setup.token)

    assert await setup.service.join_link(setup.token) == "https://site.webex.com/m/1"


@pytest.mark.parametrize("client", list(JoinClient))
async def test_following_the_trial_link_says_which_page_the_participant_was_sent_to(
    client: JoinClient,
) -> None:
    setup = await Setup(join_client=client).booked()
    await setup.service.open(setup.token)

    await setup.service.join_link(setup.token)

    joined = [
        e
        for e in setup.uow.state.booking_events[setup.booking_id]
        if e.kind is EventKind.TRIAL_JOINED
    ]
    # the page the participant really got: an embedded service's trial call opens the web app
    shape = "browser" if client is JoinClient.EMBEDDED else client.value
    assert [e.detail for e in joined] == [shape]


@pytest.mark.parametrize(
    "link", ["http://evil.example/m", "javascript:alert(1)", "", "//evil.example/m"]
)
async def test_a_trial_link_that_is_not_https_is_never_followed(setup: Setup, link: str) -> None:
    await setup.service.open(setup.token)
    booking = setup.uow.state.bookings[setup.booking_id]
    assert booking.trial is not None
    trial = replace(booking.trial, meeting=MeetingRef(booking.trial.meeting.id, link))
    setup.uow.state.bookings[setup.booking_id] = replace(booking, trial=trial)

    assert await setup.service.join_link(setup.token) is None
    assert EventKind.TRIAL_JOINED not in setup.events()  # nothing was followed


async def test_a_second_trial_removes_the_expired_one_and_binds_its_own_cleanup(
    setup: Setup,
) -> None:
    # Release audit v0.4.0 P2 (#500): the first cleanup job must not delete the newer trial,
    # and the first room must not be left behind.
    await setup.service.open(setup.token)
    first = setup.uow.state.bookings[setup.booking_id].trial
    assert first is not None
    setup.clock.advance(timedelta(minutes=31))  # expired, but before its cleanup at minute 35

    await setup.service.open(setup.token)

    second = setup.uow.state.bookings[setup.booking_id].trial
    assert second is not None
    assert second.meeting.id != first.meeting.id
    assert setup.video.deleted == [(first.meeting.id, HOST)]
    cleanup = [
        j for j in setup.uow.state.jobs[setup.booking_id] if j.type is JobType.DELETE_TRIAL_CALL
    ]
    assert [j.pinned_start for j in cleanup] == [first.expires_at, second.expires_at]


# --- the test call in the call page (ADR 0136) ------------------------------------------------


def _with_page(setup: Setup, *, enabled: bool = True) -> Setup:
    """Return ``setup`` with a trial service that knows the platform switch."""
    integration = IntegrationService(setup.uow, setup.clock, AdminService(setup.uow, setup.clock))
    setup.service = TrialCallService(
        setup.uow, setup.video, integration, setup.clock, call_page_rule(lambda: enabled)
    )
    return setup


async def test_the_test_call_of_a_service_that_uses_the_page_makes_no_meeting() -> None:
    setup = _with_page(await Setup(join_client=JoinClient.EMBEDDED).booked())

    before = await setup.service.view(setup.token)
    opened = await setup.service.open(setup.token)

    assert before.call_page is True
    assert before.state is TrialState.AVAILABLE
    assert opened == before  # nothing to open: no meeting, no count, no job
    assert setup.video.created == []
    assert setup.uow.state.bookings[setup.booking_id].trial is None
    assert setup.uow.state.bookings[setup.booking_id].trial_count == 0
    assert EventKind.TRIAL_CREATED not in setup.events()


async def test_the_test_call_needs_no_host_and_no_connection() -> None:
    setup = _with_page(await Setup(join_client=JoinClient.EMBEDDED).booked())
    setup.service = TrialCallService(
        setup.uow,
        None,  # no Service App at all
        IntegrationService(setup.uow, setup.clock, AdminService(setup.uow, setup.clock)),
        setup.clock,
        call_page_rule(lambda: True),
    )

    view = await setup.service.view(setup.token)

    assert view.state is TrialState.AVAILABLE


async def test_the_test_call_has_no_limit_on_the_number_of_tries() -> None:
    setup = _with_page(await Setup(join_client=JoinClient.EMBEDDED).booked())
    booking = setup.uow.state.bookings[setup.booking_id]
    setup.uow.state.bookings[setup.booking_id] = replace(booking, trial_count=99)

    assert (await setup.service.view(setup.token)).state is TrialState.AVAILABLE


@pytest.mark.parametrize(
    ("client", "enabled"),
    [
        (JoinClient.BROWSER, True),
        (JoinClient.CHOICE, True),
        (JoinClient.EMBEDDED, False),  # held, while the platform switch is off
    ],
)
async def test_any_other_trial_call_stays_a_meeting_with_the_chat(
    client: JoinClient, enabled: bool
) -> None:
    setup = _with_page(await Setup(join_client=client).booked(), enabled=enabled)

    view = await setup.service.open(setup.token)

    assert view.call_page is False
    assert [r.chat_enabled for r in setup.video.created] == [True]
    assert await setup.service.enter_test_call(setup.token) is None
    assert EventKind.TRIAL_JOINED not in setup.events()


async def test_opening_the_test_call_is_recorded_once_per_booking_without_content() -> None:
    setup = _with_page(await Setup(join_client=JoinClient.EMBEDDED).booked())

    first = await setup.service.enter_test_call(setup.token)
    again = await setup.service.enter_test_call(setup.token)

    assert first is not None
    assert again is not None
    joined = [
        e
        for e in setup.uow.state.booking_events[setup.booking_id]
        if e.kind is EventKind.TRIAL_JOINED
    ]
    assert [e.detail for e in joined] == ["own_page"]


async def test_the_test_call_is_off_once_the_appointment_has_started() -> None:
    setup = _with_page(await Setup(join_client=JoinClient.EMBEDDED).booked())
    booking = setup.uow.state.bookings[setup.booking_id]
    setup.clock.advance(booking.start - setup.clock.now() + timedelta(minutes=1))

    assert (await setup.service.view(setup.token)).state is TrialState.TOO_LATE
    assert await setup.service.enter_test_call(setup.token) is None
    assert EventKind.TRIAL_JOINED not in setup.events()


# --- through the organisation's own Webex connection (ADR 0131 step 3) --------------------------


async def test_the_trial_call_goes_through_the_organisations_connection_and_stays_there() -> None:
    setup = await Setup().booked()
    mine, own = FakeVideo(), FakeOrganisationDispatchers()
    own.videos[1] = mine
    service = TrialCallService(setup.uow, setup.video, setup.integration, setup.clock, None, own)

    await service.open(setup.token)
    stored = setup.uow.state.bookings[setup.booking_id]
    del own.videos[1]  # disconnected: the trial is not made again elsewhere
    view = await service.view(setup.token)

    assert len(mine.created) == 1
    assert setup.video.created == []
    assert stored.video_connection == 1
    assert view.state is TrialState.ACTIVE  # the one already made is still shown


async def test_without_any_connection_the_trial_call_is_off() -> None:
    setup = await Setup().booked()
    service = TrialCallService(
        setup.uow,
        None,
        setup.integration,
        setup.clock,
        None,
        FakeOrganisationDispatchers(),
    )

    view = await service.view(setup.token)

    assert view.state is TrialState.OFF


async def test_a_trial_call_that_raced_a_meeting_of_the_other_connection_is_not_kept() -> None:
    setup = await Setup().booked()
    mine, own = FakeVideo(), FakeOrganisationDispatchers()
    own.videos[1] = mine
    service = TrialCallService(setup.uow, setup.video, setup.integration, setup.clock, None, own)

    async def meanwhile() -> None:
        """The meeting is stored through the installation while Webex makes the trial call."""
        async with setup.uow.locked() as tx:
            await tx.save_meeting(
                setup.booking_id, MeetingRef("m-inst", "https://x/i"), connection=None
            )

    mine.before_create = meanwhile
    await service.open(setup.token)

    stored = setup.uow.state.bookings[setup.booking_id]
    assert stored.trial is None
    assert stored.video_connection is None
    assert mine.deleted == [("meeting-1", HOST)]


TRIAL_HOST = "trial@example.nl"
ACCOUNT = TrialAccount(TRIAL_HOST, "trial.webex.com")


async def _separate(account: TrialAccount | None = ACCOUNT, **group: object) -> Setup:
    """A booking of an organisation that holds its trial calls on an account of their own."""
    found = await Setup(**group).booked()
    found.service = TrialCallService(
        found.uow, found.video, found.integration, found.clock, account_of=lambda _: account
    )
    return found


async def test_the_trial_account_holds_the_trial_call_on_its_own_site_for_one_guest() -> None:
    setup = await _separate()

    view = await setup.service.open(setup.token)

    request = setup.video.created[0]
    assert (request.host_email, request.site_url) == (TRIAL_HOST, "trial.webex.com")
    assert request.join_before_host is True
    assert request.for_one_guest is True
    assert view.separate is True
    trial = setup.uow.state.bookings[setup.booking_id].trial
    assert trial is not None
    assert trial.host_email == TRIAL_HOST


async def test_without_the_account_the_trial_call_stays_as_it_was(setup: Setup) -> None:
    view = await setup.service.open(setup.token)

    request = setup.video.created[0]
    assert (request.host_email, request.site_url, request.for_one_guest) == (HOST, None, False)
    assert (view.separate, view.can_start_again) == (False, False)


async def test_a_refusal_of_the_trial_account_never_falls_back_to_the_groups_host() -> None:
    setup = await _separate()
    setup.video.error = IntegrationError("trial_not_isolated", retryable=False)

    view = await setup.service.open(setup.token)

    assert view.failed is True
    assert setup.video.created == []
    assert setup.uow.state.bookings[setup.booking_id].trial is None


async def test_two_bookings_never_share_a_trial_meeting() -> None:
    setup = await _separate()
    await setup.service.open(setup.token)
    first = setup.uow.state.bookings[setup.booking_id]
    other = replace(first, id=99, trial=None, trial_count=0, token_hash="other", public_ref="other")
    setup.uow.state.bookings[99] = other

    await setup.service.open(PublicRef("other"))

    second = setup.uow.state.bookings[99].trial
    assert first.trial is not None
    assert second is not None
    assert second.meeting.id != first.trial.meeting.id
    assert second.meeting.link != first.trial.meeting.link


async def test_a_participant_who_dropped_out_opens_a_new_trial_call_until_the_limit() -> None:
    setup = await _separate(trial_calls_per_booking=2)
    first = await setup.service.open(setup.token)
    assert first.can_start_again is True

    reused = await setup.service.open(setup.token)  # a reload or a double click makes none
    assert len(setup.video.created) == 1
    assert reused.state is TrialState.ACTIVE

    second = await setup.service.open(setup.token, again=True)
    assert len(setup.video.created) == 2
    assert setup.video.deleted == [("meeting-1", TRIAL_HOST)]
    assert (second.calls_left, second.can_start_again) == (0, False)

    await setup.service.open(setup.token, again=True)
    assert len(setup.video.created) == 2


async def test_a_trial_call_on_the_groups_host_is_never_replaced(setup: Setup) -> None:
    await setup.service.open(setup.token)
    await setup.service.open(setup.token, again=True)

    assert len(setup.video.created) == 1


async def test_two_requests_for_a_new_trial_call_keep_the_first() -> None:
    setup = await _separate()
    await setup.service.open(setup.token)

    async def meanwhile() -> None:
        await setup.service.open(setup.token, again=True)

    setup.video.before_create = meanwhile
    await setup.service.open(setup.token, again=True)

    stored = setup.uow.state.bookings[setup.booking_id]
    assert stored.trial is not None
    assert stored.trial.meeting.id == "meeting-2"
    assert stored.trial_count == 2
    assert setup.video.deleted == [("meeting-1", TRIAL_HOST), ("meeting-3", TRIAL_HOST)]
