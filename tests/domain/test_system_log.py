"""System events (ADR 0031): what the platform did on its own, at the level it happened."""

from datetime import timedelta

import pytest

from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Category, Outcome, Source
from app.domain.scheduling import ScheduleRule
from app.domain.services import BookingService
from app.domain.system_log import EventRetention, SystemLog
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW, TEST_TOKEN_KEY, book, make_group, window


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = State()
    state.organisation_slugs = {1: "demo"}
    state.groups[1] = make_group(id=1, organisation_id=1, slug="balie")
    state.rules[1] = [ScheduleRule(weekday=0, window=window(capacity=1))]
    return InMemoryUnitOfWork(state)


async def test_a_booking_event_lands_on_the_bookings_group(uow: InMemoryUnitOfWork) -> None:
    receipt = await book(BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0))
    booking_id = receipt.booking.id

    await SystemLog(uow, FixedClock(NOW)).record(
        "job.send_reminder", Outcome.RETRY, booking_id=booking_id, reason="timeout", detail="x:1"
    )

    assert uow.state.audit == [
        AuditEvent(
            NOW,
            SYSTEM_ACTOR,
            "job.send_reminder",
            Outcome.RETRY,
            "timeout",
            "demo",
            "balie",
            "x:1",
            Source.SYSTEM,
            booking_id,
        )
    ]


async def test_an_event_about_an_organisation_lands_on_that_organisation(
    uow: InMemoryUnitOfWork,
) -> None:
    uow.state.organisation_slugs[2] = "other"  # a real organisation that is not the group's
    await SystemLog(uow, FixedClock(NOW)).record(
        "wallboard.refusal_alert", Outcome.FAILURE, organisation_slug="demo", reason="network"
    )
    await SystemLog(uow, FixedClock(NOW)).record(
        "wallboard.refusal_alert", Outcome.FAILURE, group_slug="balie", organisation_slug="other"
    )

    organisation_level, group_level = uow.state.audit
    assert (organisation_level.organisation, organisation_level.group) == ("demo", None)
    assert (group_level.organisation, group_level.group) == ("demo", "balie")  # the group wins


@pytest.mark.parametrize("booking_id", [None, 999])
async def test_without_a_known_booking_the_event_is_global(
    uow: InMemoryUnitOfWork, booking_id: int | None
) -> None:
    await SystemLog(uow, FixedClock(NOW)).record(
        "job.purge_pii", Outcome.SKIPPED, booking_id=booking_id
    )

    [event] = uow.state.audit
    assert (event.organisation, event.group, event.booking_id) == (None, None, booking_id)
    assert event.source is Source.SYSTEM


async def test_prune_removes_old_system_events_only(uow: InMemoryUnitOfWork) -> None:
    old = NOW - timedelta(days=91)
    uow.state.audit = [
        AuditEvent(old, SYSTEM_ACTOR, "job.send_reminder", Outcome.SUCCESS, source=Source.SYSTEM),
        AuditEvent(old, "o-1", "group.edit", Outcome.SUCCESS),
        AuditEvent(NOW, SYSTEM_ACTOR, "job.send_reminder", Outcome.SUCCESS, source=Source.SYSTEM),
    ]

    removed = await SystemLog(uow, FixedClock(NOW)).prune(EventRetention())

    assert removed == 1
    assert [(e.at, e.source) for e in uow.state.audit] == [
        (old, Source.ADMIN),
        (NOW, Source.SYSTEM),
    ]


async def test_every_category_has_its_own_retention(uow: InMemoryUnitOfWork) -> None:
    # ADR 0040, part 4: admin actions 2 years (product owner), security 1 year, debug 7 days.
    def event(days: int, category: Category) -> AuditEvent:
        source = Source.ADMIN if category is Category.AUDIT else Source.SYSTEM
        return AuditEvent(
            NOW - timedelta(days=days),
            "x",
            f"{category.value}.{days}",
            Outcome.SUCCESS,
            source=source,
            category=category,
        )

    uow.state.audit = [
        event(731, Category.AUDIT),
        event(729, Category.AUDIT),
        event(366, Category.SECURITY),
        event(364, Category.SECURITY),
        event(8, Category.DIAGNOSTIC),
        event(6, Category.DIAGNOSTIC),
    ]

    removed = await SystemLog(uow, FixedClock(NOW)).prune(EventRetention())

    assert removed == 3
    assert [e.action for e in uow.state.audit] == ["audit.729", "security.364", "diagnostic.6"]
