"""The booking page asks for the provider as the worker does (ADR 0139 point 4)."""

from dataclasses import replace
from datetime import timedelta

from app.domain.admin import AdminService
from app.domain.booking import MeetingRef, TrialCall
from app.domain.call_service import CallService
from app.domain.integration import IntegrationService
from app.domain.meeting_gap import MeetingGap
from app.domain.scheduling import ScheduleRule
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeOrganisationDispatchers, FakeVideo
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW, TEST_TOKEN_KEY, book, make_group, window

GROUP = make_group(id=1, slug="balie", name="Balie", video_host_email="host@example.nl")


async def _calls() -> tuple[CallService, InMemoryUnitOfWork]:
    state = State()
    state.groups[1] = GROUP
    state.rules[1] = [ScheduleRule(weekday=0, window=window(capacity=1))]
    uow = InMemoryUnitOfWork(state)
    clock = FixedClock(NOW)
    integration = IntegrationService(uow, clock, AdminService(uow, clock))
    calls = CallService(
        uow,
        integration,
        FakeVideo(),  # the installation's Service App is there
        {},
        lambda b, g: "label",
        organisations=FakeOrganisationDispatchers(),
        organisation_video=FakeOrganisationDispatchers(),
    )
    return calls, uow


async def test_a_new_booking_goes_through_the_installation_when_nothing_else_exists() -> None:
    calls, uow = await _calls()
    receipt = await book(BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0))

    gap = await calls.meeting_gap(receipt.booking, GROUP, [])

    assert gap is MeetingGap.NO_JOB  # a provider exists: the next fact is the missing job


async def test_a_booking_whose_trial_call_used_a_connection_that_is_gone_has_no_provider() -> None:
    # The worker keeps such a booking's meetings with the connection that made the trial call
    # (``for_booking``); the installation's Service App cannot reach them, so the page must
    # say so and not claim a meeting can be made.
    calls, uow = await _calls()
    receipt = await book(BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0))
    trial = TrialCall(MeetingRef("t-1"), NOW + timedelta(hours=1))
    booking = replace(receipt.booking, trial=trial, video_connection=7)

    gap = await calls.meeting_gap(booking, GROUP, [])

    assert gap is MeetingGap.NO_PROVIDER


async def test_a_new_meeting_can_be_made_with_the_installation_s_service_app() -> None:
    calls, _ = await _calls()

    assert await calls.can_make_meetings(GROUP) is True


async def test_no_meeting_can_be_made_without_any_connection() -> None:
    state = State()
    state.groups[1] = GROUP
    uow = InMemoryUnitOfWork(state)
    clock = FixedClock(NOW)
    calls = CallService(
        uow,
        IntegrationService(uow, clock, AdminService(uow, clock)),
        None,
        {},
        lambda b, g: "label",
        organisations=FakeOrganisationDispatchers(),
        organisation_video=FakeOrganisationDispatchers(),
    )

    assert await calls.can_make_meetings(GROUP) is False
