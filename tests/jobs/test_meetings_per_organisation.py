"""A booking's meetings go through its organisation's own Webex connection (ADR 0131 step 3).

``create_video_room`` makes the meeting through the organisation's complete connection and
records which connection made it; deleting it later goes through that same connection, also
when the organisation connected or disconnected in between (point 6). A meeting whose connection
is gone is left alone: nothing else may reach it.
"""

from dataclasses import replace
from datetime import timedelta

from app.domain.admin import AdminService
from app.domain.audit import Outcome
from app.domain.booking import MeetingRef, TrialCall
from app.domain.call_service import CONNECTION_CHANGED, NO_CONNECTION
from app.domain.integration import IntegrationService
from app.domain.job_plan import JobType
from app.domain.pool_booking import PoolBookings
from app.domain.request_work import RequestWork
from app.i18n import Translator, load_catalogues
from app.jobs.calls import STALE
from app.jobs.messages import MessageComposer
from app.jobs.runner import JobRunner
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeOrganisationDispatchers, FakeVideo
from tests.fakes.jobs import FakeQueue, job
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.domain import NOW, TEST_TOKEN_KEY
from tests.support.request_work import VIDEO_FLOW, book, world

HOST = "host@voorbeeld.nl"
ORG = 1
"""The organisation of the request-work world's service."""


def hosted() -> InMemoryUnitOfWork:
    """Return the request-work world whose service has a video host."""
    uow = world()
    uow.state.groups[1] = replace(uow.state.groups[1], video_host_email=HOST)
    return uow


def _skipped(uow: InMemoryUnitOfWork) -> list[tuple[str, str]]:
    """Return the skipped jobs' audit events as (action, reason)."""
    return [(e.action, e.reason) for e in uow.state.audit if e.outcome is Outcome.SKIPPED]


async def run(
    uow: InMemoryUnitOfWork,
    installation: FakeVideo | None,
    own: FakeOrganisationDispatchers,
    jobs: FakeQueue,
) -> None:
    """Run the due jobs with the installation's meetings and the organisations' own; one key."""
    work = RequestWork(
        PoolBookings(FixedClock(NOW), treatment_buffer=5), lease_minutes=5, unresolved_hours=24
    )
    clock = FixedClock(NOW)
    await JobRunner(
        jobs,
        uow,
        clock,
        None,
        MessageComposer(Translator(load_catalogues()), TEST_TOKEN_KEY, "http://x"),
        video=installation,
        integration=IntegrationService(uow, clock, AdminService(uow, clock)),
        request_work=work,
        organisation_video=own,
        guest_keys=lambda: [b"k" * 32],
    ).run_due()


async def test_the_meeting_is_made_through_the_organisations_connection_and_recorded() -> None:
    uow, installation, mine = hosted(), FakeVideo(), FakeVideo()
    own = FakeOrganisationDispatchers()
    own.videos[ORG] = mine
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)

    await run(uow, installation, own, FakeQueue([job(booking_id, JobType.CREATE_VIDEO_ROOM)]))

    assert len(mine.created) == 1
    assert installation.created == []
    assert uow.state.bookings[booking_id].video_connection == ORG


async def test_without_an_installation_the_organisations_connection_still_makes_meetings() -> None:
    uow, mine = hosted(), FakeVideo()
    own = FakeOrganisationDispatchers()
    own.videos[ORG] = mine
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)

    await run(uow, None, own, FakeQueue([job(booking_id, JobType.CREATE_VIDEO_ROOM)]))

    assert len(mine.created) == 1


async def test_a_meeting_is_deleted_through_the_connection_that_made_it() -> None:
    uow, installation, mine = hosted(), FakeVideo(), FakeVideo()
    own = FakeOrganisationDispatchers()
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)
    await run(uow, installation, own, FakeQueue([job(booking_id, JobType.CREATE_VIDEO_ROOM)]))
    assert uow.state.bookings[booking_id].video_connection is None  # the installation made it

    own.videos[ORG] = mine  # the organisation connects afterwards
    delete = job(booking_id, JobType.DELETE_VIDEO_ROOM, pinned=None)
    await run(uow, installation, own, FakeQueue([delete]))

    assert installation.deleted == [("meeting-1", HOST)]
    assert mine.deleted == []


async def test_a_meeting_whose_connection_is_gone_is_left_alone() -> None:
    uow, installation, mine = hosted(), FakeVideo(), FakeVideo()
    own = FakeOrganisationDispatchers()
    own.videos[ORG] = mine
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)
    await run(uow, installation, own, FakeQueue([job(booking_id, JobType.CREATE_VIDEO_ROOM)]))

    del own.videos[ORG]  # the organisation removed its connection
    delete = job(booking_id, JobType.DELETE_VIDEO_ROOM, pinned=None)
    await run(uow, installation, own, FakeQueue([delete]))

    assert mine.deleted == []
    assert installation.deleted == []  # never another connection in its place
    assert _skipped(uow) == [("job.delete_video_room", NO_CONNECTION)]


async def test_a_guest_whose_connection_is_gone_is_skipped_for_that_reason() -> None:
    """The first name stays at that Webex organisation: the audit says why, not the keys."""
    uow, installation, mine = hosted(), FakeVideo(), FakeVideo()
    own = FakeOrganisationDispatchers()
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)
    uow.state.bookings[booking_id] = replace(uow.state.bookings[booking_id], video_connection=ORG)

    rename = job(booking_id, JobType.RENAME_GUEST, pinned=None)
    await run(uow, installation, own, FakeQueue([rename]))

    assert installation.guests == mine.guests == []
    assert _skipped(uow) == [("job.rename_guest", NO_CONNECTION)]


async def test_a_trial_call_whose_connection_is_gone_is_skipped_for_that_reason() -> None:
    uow, installation = hosted(), FakeVideo()
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)
    trial = TrialCall(MeetingRef("trial-1", "https://x/t"), NOW + timedelta(minutes=30))
    async with uow.locked() as tx:
        await tx.save_trial_call(booking_id, trial, connection=ORG)

    delete = job(booking_id, JobType.DELETE_TRIAL_CALL, pinned=None)
    await run(uow, installation, FakeOrganisationDispatchers(), FakeQueue([delete]))

    assert installation.deleted == []
    assert uow.state.bookings[booking_id].trial == trial  # kept: the runbook's to clean up
    assert _skipped(uow) == [("job.delete_trial_call", NO_CONNECTION)]


async def test_without_any_connection_a_new_meeting_is_skipped_for_that_reason() -> None:
    uow = hosted()
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)

    create = job(booking_id, JobType.CREATE_VIDEO_ROOM)
    await run(uow, None, FakeOrganisationDispatchers(), FakeQueue([create]))

    assert uow.state.bookings[booking_id].meeting is None
    assert _skipped(uow) == [("job.create_video_room", NO_CONNECTION)]


async def test_a_job_with_its_own_reason_keeps_it_without_a_connection() -> None:
    """The connection is asked only once a job has work: a moved booking stays ``stale``."""
    uow = hosted()
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)
    moved = uow.state.bookings[booking_id].start + timedelta(days=1)

    create = job(booking_id, JobType.CREATE_VIDEO_ROOM, pinned=moved)
    await run(uow, None, FakeOrganisationDispatchers(), FakeQueue([create]))

    assert _skipped(uow) == [("job.create_video_room", STALE)]


async def test_a_meeting_after_a_trial_call_goes_through_the_trial_calls_connection() -> None:
    """Point 5: all of a booking's meetings sit at one Webex organisation."""
    uow, installation, mine = hosted(), FakeVideo(), FakeVideo()
    own = FakeOrganisationDispatchers()
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)
    trial = TrialCall(MeetingRef("trial-1", "https://x/t"), NOW + timedelta(minutes=30))
    async with uow.locked() as tx:  # the trial call came through the installation
        await tx.save_trial_call(booking_id, trial, connection=None)

    own.videos[ORG] = mine  # then the organisation connected
    await run(uow, installation, own, FakeQueue([job(booking_id, JobType.CREATE_VIDEO_ROOM)]))

    assert len(installation.created) == 1
    assert mine.created == []
    assert uow.state.bookings[booking_id].video_connection is None


async def test_a_meeting_that_raced_a_trial_call_elsewhere_is_deleted_and_retried() -> None:
    uow, installation, mine = hosted(), FakeVideo(), FakeVideo()
    own = FakeOrganisationDispatchers()
    own.videos[ORG] = mine
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)
    trial = TrialCall(MeetingRef("trial-1", "https://x/t"), NOW + timedelta(minutes=30))

    async def meanwhile() -> None:
        """The trial call is stored through the installation while Webex makes the meeting."""
        async with uow.locked() as tx:
            await tx.save_trial_call(booking_id, trial, connection=None)

    mine.before_create = meanwhile
    jobs = FakeQueue([job(booking_id, JobType.CREATE_VIDEO_ROOM)])
    await run(uow, installation, own, jobs)

    stored = uow.state.bookings[booking_id]
    assert stored.meeting is None
    assert stored.video_connection is None  # the trial call's
    assert mine.deleted == [("meeting-1", HOST)]
    assert [error for _, _, error in jobs.retried] == [CONNECTION_CHANGED]


async def test_a_meeting_that_lost_to_another_runs_meeting_is_deleted_and_the_other_kept() -> None:
    """Two runs made a meeting at once: the second never replaces the first, it removes its own."""
    uow, installation, mine = hosted(), FakeVideo(), FakeVideo()
    own = FakeOrganisationDispatchers()
    own.videos[ORG] = mine
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)
    first = MeetingRef("m-first", "https://x/f")

    async def meanwhile() -> None:
        async with uow.locked() as tx:
            await tx.save_meeting(booking_id, first, connection=ORG)

    mine.before_create = meanwhile
    await run(uow, installation, own, FakeQueue([job(booking_id, JobType.CREATE_VIDEO_ROOM)]))

    assert uow.state.bookings[booking_id].meeting == first
    assert [m for m, _ in mine.deleted] == ["meeting-1"]
    assert _skipped(uow) == []


async def test_a_meeting_whose_booking_went_meanwhile_is_deleted() -> None:
    uow, installation, mine = hosted(), FakeVideo(), FakeVideo()
    own = FakeOrganisationDispatchers()
    own.videos[ORG] = mine
    booking_id = await book(uow, FixedClock(NOW), VIDEO_FLOW)

    async def meanwhile() -> None:
        uow.state.bookings.pop(booking_id)

    mine.before_create = meanwhile
    await run(uow, installation, own, FakeQueue([job(booking_id, JobType.CREATE_VIDEO_ROOM)]))

    assert [m for m, _ in mine.deleted] == ["meeting-1"]  # never left at Webex unpointed
