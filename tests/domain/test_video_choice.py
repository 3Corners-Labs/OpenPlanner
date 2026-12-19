"""Which connection a meeting goes through (ADR 0131 step 3, points 5 and 6).

New meetings take the organisation's own complete connection, else the installation's Service
App; a booking that has a meeting keeps the connection that made it, and a connection that is
gone reaches nothing.
"""

from dataclasses import replace
from datetime import timedelta

from app.domain.booking import Booking, BookingStatus, MeetingRef, TrialCall
from app.domain.video_choice import VideoChoice, has_meeting
from tests.fakes.integrations import FakeOrganisationDispatchers, FakeVideo
from tests.support.domain import NOW

ORG = 7


def own(videos: dict[int, FakeVideo]) -> FakeOrganisationDispatchers:
    """Return ``OrganisationVideo`` with these organisations' own meetings."""
    organisations = FakeOrganisationDispatchers()
    organisations.videos.update(videos)
    return organisations


def make_booking() -> Booking:
    """Return a confirmed booking without a meeting."""
    return Booking(
        id=1,
        group_id=1,
        slot_id=1,
        start=NOW,
        end=NOW + timedelta(minutes=30),
        status=BookingStatus.CONFIRMED,
        contact=None,
        locale="nl",
        token_hash="h",
        created_at=NOW,
    )


def met(booking: Booking, connection: int | None) -> Booking:
    """Return ``booking`` with a meeting made through ``connection``."""
    return replace(booking, meeting=MeetingRef("m-1", "https://x/1"), video_connection=connection)


async def test_a_new_meeting_takes_the_organisations_own_connection_first() -> None:
    installation, mine = FakeVideo(), FakeVideo()
    choice = VideoChoice(installation, own({ORG: mine}))

    chosen = await choice.for_new(ORG)

    assert chosen is not None
    assert (chosen.connection, chosen.provider) == (ORG, mine)


async def test_without_its_own_connection_a_new_meeting_goes_through_the_installation() -> None:
    installation = FakeVideo()

    chosen = await VideoChoice(installation, own({})).for_new(ORG)

    assert chosen is not None
    assert (chosen.connection, chosen.provider) == (None, installation)


async def test_with_neither_there_is_no_meeting() -> None:
    assert await VideoChoice(None, own({})).for_new(ORG) is None
    assert await VideoChoice(None).for_new(ORG) is None
    assert not VideoChoice(None).configured
    assert VideoChoice(None, own({})).configured


async def test_a_booking_with_a_meeting_keeps_the_connection_that_made_it() -> None:
    installation, mine = FakeVideo(), FakeVideo()
    choice = VideoChoice(installation, own({ORG: mine}))
    booking = met(make_booking(), None)  # made before the organisation connected

    chosen = await choice.for_booking(booking, ORG)

    assert chosen is not None
    assert (chosen.connection, chosen.provider) == (None, installation)


async def test_a_trial_alone_also_binds_the_booking_to_its_connection() -> None:
    mine = FakeVideo()
    trial = TrialCall(MeetingRef("t-1", "https://x/t"), NOW)
    booking = replace(make_booking(), trial=trial, video_connection=ORG)
    assert has_meeting(booking)

    chosen = await VideoChoice(FakeVideo(), own({ORG: mine})).for_booking(booking, ORG)

    assert chosen is not None
    assert chosen.provider is mine


async def test_a_connection_that_is_gone_reaches_nothing() -> None:
    choice = VideoChoice(FakeVideo(), own({}))

    assert await choice.for_connection(ORG) is None
    assert await VideoChoice(FakeVideo()).for_connection(ORG) is None
    assert await VideoChoice(None, own({ORG: FakeVideo()})).for_connection(None) is None
    assert await choice.for_booking(met(make_booking(), ORG), ORG) is None
