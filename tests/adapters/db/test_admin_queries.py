"""Scoped admin queries (ADR 0014): the SQL filter is the database side of decide()."""

import inspect
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.models import BookingRow, ScheduleRuleRow, SlotRow
from app.adapters.db.seed import seed_demo
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.audit import (
    SYSTEM_ACTOR,
    AuditEntry,
    AuditEvent,
    AuditFilter,
    Category,
    Level,
    Outcome,
    Source,
)
from app.domain.authorization import Scope
from app.domain.booking import Slot
from app.domain.diagnostic_mode import DiagnosticMode
from app.domain.event_context import bind_actor_role, trace_scope
from app.domain.ports import Transaction
from app.domain.staff import StaffMember
from tests.support.domain import NOW

EVERYTHING = Scope(everything=True)


@pytest.mark.parametrize(
    ("scope", "expected"),
    [
        (EVERYTHING, ["andere-team", "demo"]),
        (Scope(organisations=frozenset({"demo"})), ["demo"]),
        (Scope(groups=frozenset({("andere", "andere-team")})), ["andere-team"]),
        (
            Scope(organisations=frozenset({"demo"}), groups=frozenset({("andere", "andere-team")})),
            ["andere-team", "demo"],
        ),
        (Scope(organisations=frozenset({"nope"})), []),
        (Scope(), []),
    ],
)
async def test_list_groups_respects_the_scope(
    engine: AsyncEngine, scope: Scope, expected: list[str]
) -> None:
    await seed_demo(engine)

    async with SqlUnitOfWork(engine).read() as tx:
        groups = await tx.list_groups(scope)

    assert [g.group.slug for g in groups] == expected


async def test_an_archived_group_moves_to_the_archived_list_and_keeps_its_row(
    engine: AsyncEngine,
) -> None:
    """ADR 0084: ``archived_at`` round-trips, and the default list leaves archived groups out."""
    await seed_demo(engine)
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_group(replace(group, archived_at=NOW))

    async with uow.read() as tx:
        in_use = [s.group.slug for s in await tx.list_groups(EVERYTHING)]
        archived = await tx.list_groups(EVERYTHING, archived=True)
        still_there = await tx.get_group("demo")

    assert in_use == ["andere-team"]
    assert [(s.group.slug, s.group.archived_at) for s in archived] == [("demo", NOW)]
    assert still_there is not None
    assert still_there.is_archived


async def test_group_summary_carries_the_organisation(engine: AsyncEngine) -> None:
    await seed_demo(engine)

    async with SqlUnitOfWork(engine).read() as tx:
        summary = await tx.get_group_summary("andere-team")
        missing = await tx.get_group_summary("nope")

    assert summary is not None
    assert (summary.organisation_slug, summary.organisation_name) == ("andere", "Andere acme")
    assert missing is None


async def test_audit_events_are_stored_and_scoped(engine: AsyncEngine) -> None:
    uow = SqlUnitOfWork(engine)
    events = [
        AuditEvent(NOW, "sub-1", "admin.login", Outcome.SUCCESS),
        AuditEvent(
            NOW + timedelta(seconds=1),
            "sub-1",
            "group.view",
            Outcome.DENIED,
            "out_of_scope",
            "andere",
            "andere-team",
        ),
        AuditEvent(
            NOW + timedelta(seconds=2),
            "sub-2",
            "group.view",
            Outcome.SUCCESS,
            "group",
            "demo",
            "demo",
        ),
    ]
    async with uow.locked() as tx:
        for event in events:
            await tx.add_audit_event(event)

    async with uow.read() as tx:
        everything = await tx.list_audit_events(EVERYTHING)
        demo = await tx.list_audit_events(Scope(organisations=frozenset({"demo"})))
        limited = await tx.list_audit_events(EVERYTHING, limit=1)

    assert [e.event.action for e in everything] == ["group.view", "group.view", "admin.login"]
    assert everything[0] == AuditEntry(events[2])
    assert demo == [AuditEntry(events[2])]
    assert limited == [AuditEntry(events[2])]


async def test_audit_entries_carry_the_latest_profile_name(engine: AsyncEngine) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.add_audit_event(AuditEvent(NOW, "sub-1", "admin.login", Outcome.SUCCESS))
        await tx.add_audit_event(AuditEvent(NOW, "sub-2", "admin.login", Outcome.SUCCESS))
        await tx.save_staff(_staff("Old Name"))
    async with uow.locked() as tx:
        await tx.save_staff(_staff("Gina Groep"))

    async with uow.read() as tx:
        entries = await tx.list_audit_events(EVERYTHING)

    assert {e.event.actor: e.actor_name for e in entries} == {"sub-1": "Gina Groep", "sub-2": None}


async def test_the_actors_role_is_stored_and_read_back(engine: AsyncEngine) -> None:
    # ADR 0103 point 7: the CSV export carries actor.role, so the row keeps it.
    uow = SqlUnitOfWork(engine)
    with trace_scope():
        bind_actor_role("org_admin")
        event = AuditEvent(NOW, "sub-1", "group.edit", Outcome.SUCCESS, organisation="demo")
    async with uow.locked() as tx:
        await tx.add_audit_event(event)

    async with uow.read() as tx:
        (entry,) = await tx.list_audit_events(EVERYTHING)

    assert entry.event.actor_role == "org_admin"


def _staff(name: str) -> StaffMember:
    return StaffMember("sub-1", name, frozenset(), frozenset(), NOW, NOW, NOW)


def _system(at_offset: int, outcome: Outcome, org: str | None, group: str | None) -> AuditEvent:
    return AuditEvent(
        NOW + timedelta(seconds=at_offset),
        SYSTEM_ACTOR,
        "job.send_reminder",
        outcome,
        "timeout" if outcome is Outcome.RETRY else "",
        org,
        group,
        "attempt:2,channel:sms",
        Source.SYSTEM,
        42 if group else None,
    )


async def test_audit_scope_is_exact_per_level(engine: AsyncEngine) -> None:
    # ADR 0031: global, organisation and group events; each admin sees their level and below.
    uow = SqlUnitOfWork(engine)
    global_event = _system(0, Outcome.FAILURE, None, None)
    org_event = AuditEvent(
        NOW + timedelta(seconds=1), "o", "holidays.assign", Outcome.SUCCESS, organisation="demo"
    )
    group_event = _system(2, Outcome.RETRY, "demo", "demo")
    other_group = _system(3, Outcome.SUCCESS, "andere", "andere-team")
    async with uow.locked() as tx:
        for event in (global_event, org_event, group_event, other_group):
            await tx.add_audit_event(event)

    async with uow.read() as tx:
        group_admin = await tx.list_audit_events(Scope(groups=frozenset({("demo", "demo")})))
        org_admin = await tx.list_audit_events(Scope(organisations=frozenset({"demo"})))
        superuser = await tx.list_audit_events(EVERYTHING)

    assert [e.event for e in group_admin] == [group_event]
    assert [e.event for e in org_admin] == [group_event, org_event]
    assert len(superuser) == 4


@pytest.mark.parametrize(
    ("narrow", "expected"),
    [
        (AuditFilter(source=Source.SYSTEM), [3, 1]),
        (AuditFilter(source=Source.ADMIN), [2]),
        (AuditFilter(problems_only=True), [3, 2]),
        (AuditFilter(group="demo"), [3, 2, 1]),
        (AuditFilter(booking_id=42), [3, 1]),
        (AuditFilter(group="andere-team"), []),  # outside the scope stays outside
        # Subjects (ADR 0067): action prefixes; a `_` in a prefix is a character, not a wildcard.
        (AuditFilter(actions=frozenset({"group."})), [2]),
        (AuditFilter(actions=frozenset({"job.send_", "group.view"})), [3, 2, 1]),
        (AuditFilter(actions=frozenset({"job_send"})), []),
    ],
)
async def test_audit_filter_narrows_within_the_scope(
    engine: AsyncEngine, narrow: AuditFilter, expected: list[int]
) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.add_audit_event(_system(1, Outcome.SUCCESS, "demo", "demo"))
        await tx.add_audit_event(
            AuditEvent(
                NOW + timedelta(seconds=2),
                "o",
                "group.view",
                Outcome.DENIED,
                "out_of_scope",
                "demo",
                "demo",
            )
        )
        await tx.add_audit_event(_system(3, Outcome.RETRY, "demo", "demo"))
        await tx.add_audit_event(_system(4, Outcome.FAILURE, "andere", "andere-team"))

    async with uow.read() as tx:
        found = await tx.list_audit_events(Scope(organisations=frozenset({"demo"})), 100, narrow)

    assert [int((e.event.at - NOW).total_seconds()) for e in found] == expected


async def test_old_system_events_are_deleted_admin_actions_kept(engine: AsyncEngine) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.add_audit_event(_system(0, Outcome.SUCCESS, "demo", "demo"))
        await tx.add_audit_event(AuditEvent(NOW, "o", "group.edit", Outcome.SUCCESS))
        await tx.add_audit_event(_system(10, Outcome.SUCCESS, "demo", "demo"))

    async with uow.locked() as tx:
        removed = await tx.delete_audit_events(Category.SYSTEM, NOW + timedelta(seconds=5))
    async with uow.read() as tx:
        left = await tx.list_audit_events(EVERYTHING)

    assert removed == 1
    assert [(e.event.source, e.event.booking_id) for e in left] == [
        (Source.SYSTEM, 42),
        (Source.ADMIN, None),
    ]


async def test_successes_are_counted_per_actor_and_action_since_a_moment(
    engine: AsyncEngine,
) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        for minutes, actor, action, outcome in (
            (-90, "g-1", "bookings.view", Outcome.SUCCESS),  # more than an hour ago
            (-30, "g-1", "bookings.view", Outcome.SUCCESS),
            (-20, "g-1", "bookings.view", Outcome.DENIED),  # a refused request
            (-15, "g-1", "bookings.manage", Outcome.SUCCESS),  # another action
            (-10, "g-2", "bookings.view", Outcome.SUCCESS),  # someone else
            (0, "g-1", "bookings.view", Outcome.SUCCESS),
        ):
            at = NOW + timedelta(minutes=minutes)
            await tx.add_audit_event(AuditEvent(at, actor, action, outcome, "", "demo", "demo"))

    async with uow.read() as tx:
        count = await tx.count_audit_events(
            "bookings.view", NOW - timedelta(hours=1), actor="g-1", outcome=Outcome.SUCCESS
        )

    assert count == 2


async def test_events_are_counted_per_action_since_a_moment_unless_narrowed(
    engine: AsyncEngine,
) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        for minutes, action, outcome in (
            (-90, "auth.entitlement_mismatch", Outcome.FAILURE),  # before the moment
            (-30, "auth.entitlement_mismatch", Outcome.FAILURE),
            (-5, "auth.entitlement_mismatch", Outcome.SUCCESS),  # the outcome does not matter
            (-5, "bookings.view", Outcome.FAILURE),  # another action
        ):
            at = NOW + timedelta(minutes=minutes)
            await tx.add_audit_event(AuditEvent(at, "g-1", action, outcome, ""))

    async with uow.read() as tx:
        count = await tx.count_audit_events("auth.entitlement_mismatch", NOW - timedelta(hours=1))

    assert count == 2


def test_every_listing_query_requires_a_scope() -> None:
    # ADR 0014: a new list_* method without a Scope parameter fails this test.
    listings = [name for name in dir(Transaction) if name.startswith("list_")]

    assert listings, "no listing queries found"
    for name in listings:
        parameters = inspect.signature(getattr(Transaction, name)).parameters
        assert "scope" in parameters, name
        assert parameters["scope"].annotation in (Scope, "Scope"), name
        assert parameters["scope"].default is inspect.Parameter.empty, name


async def test_audit_events_keep_the_event_schema_fields(engine: AsyncEngine) -> None:
    # ADR 0040, part 2: id, level, category, trace and service survive the round trip.
    uow = SqlUnitOfWork(engine)
    event = AuditEvent(
        NOW,
        SYSTEM_ACTOR,
        "webhook.rejected",
        Outcome.FAILURE,
        source=Source.SYSTEM,
        category=Category.SECURITY,
        trace_id="b" * 32,
        service="web",
    )
    async with uow.locked() as tx:
        await tx.add_audit_event(event)

    async with uow.read() as tx:
        (entry,) = await tx.list_audit_events(EVERYTHING)

    stored = entry.event
    assert stored == event
    assert (stored.event_id, stored.trace_id, stored.service) == (event.event_id, "b" * 32, "web")
    assert (stored.category, stored.level) == (Category.SECURITY, Level.ERROR)


async def test_the_sql_filter_narrows_by_level_category_period_and_trace(
    engine: AsyncEngine,
) -> None:
    # ADR 0040, part 3: the adapter applies the same rules as AuditFilter.matches.
    uow = SqlUnitOfWork(engine)
    events = [
        AuditEvent(NOW, "sub-1", "admin.login", Outcome.SUCCESS, trace_id="a" * 32),
        AuditEvent(
            NOW + timedelta(minutes=1),
            SYSTEM_ACTOR,
            "webhook.rejected",
            Outcome.DENIED,
            source=Source.SYSTEM,
            category=Category.SECURITY,
        ),
        AuditEvent(
            NOW + timedelta(minutes=2), SYSTEM_ACTOR, "job.x", Outcome.FAILURE, source=Source.SYSTEM
        ),
    ]
    async with uow.locked() as tx:
        for event in events:
            await tx.add_audit_event(event)

    filters = [
        AuditFilter(min_level=Level.WARNING),
        AuditFilter(category=Category.SECURITY),
        AuditFilter(since=NOW + timedelta(minutes=1), until=NOW + timedelta(minutes=2)),
        AuditFilter(trace_id="a" * 32),
    ]
    async with uow.read() as tx:
        for narrow in filters:
            found = [e.event for e in await tx.list_audit_events(EVERYTHING, narrow=narrow)]
            assert found == [e for e in reversed(events) if narrow.matches(e)]
            assert found


async def test_diagnostic_modes_round_trip_replace_and_end(engine: AsyncEngine) -> None:
    # ADR 0040, part 4: one mode per target; ended modes are not active.
    uow = SqlUnitOfWork(engine)
    group = DiagnosticMode("demo", "balie", NOW + timedelta(hours=24), "s-1")
    organisation = DiagnosticMode("demo", None, NOW + timedelta(hours=1), "s-1")
    async with uow.locked() as tx:
        await tx.save_diagnostic_mode(group)
        await tx.save_diagnostic_mode(organisation)
        await tx.save_diagnostic_mode(replace(group, until=NOW + timedelta(hours=2)))

    async with uow.locked() as tx:
        active = await tx.active_diagnostic_modes(NOW)
        later = await tx.active_diagnostic_modes(NOW + timedelta(hours=1))
        ended = await tx.end_diagnostic_mode("demo", None, NOW)
        again = await tx.end_diagnostic_mode("demo", None, NOW)
    async with uow.locked() as tx:
        braked = await tx.end_all_diagnostic_modes(NOW)
        left = await tx.active_diagnostic_modes(NOW)

    assert active == [organisation, replace(group, until=NOW + timedelta(hours=2))]
    assert later == [replace(group, until=NOW + timedelta(hours=2))]
    assert (ended, again, braked, left) == (True, False, 1, [])


async def test_events_are_pruned_per_category(engine: AsyncEngine) -> None:
    uow = SqlUnitOfWork(engine)
    kept = AuditEvent(NOW, "sub-9", "admin.logout", Outcome.SUCCESS)
    async with uow.locked() as tx:
        await tx.add_audit_event(kept)
        await tx.add_audit_event(
            AuditEvent(
                NOW,
                SYSTEM_ACTOR,
                "job.run",
                Outcome.SUCCESS,
                source=Source.SYSTEM,
                category=Category.DIAGNOSTIC,
                level=Level.DEBUG,
            )
        )
    async with uow.locked() as tx:
        removed = await tx.delete_audit_events(Category.DIAGNOSTIC, NOW + timedelta(seconds=1))
        left = await tx.list_audit_events(EVERYTHING)

    assert removed == 1
    assert [e.event for e in left] == [kept]


async def test_an_archived_group_is_erasable_once_nothing_refers_to_it(
    engine: AsyncEngine,
) -> None:
    """ADR 0084 step 3: the RESTRICT tables keep the group; the cascades take the rest."""
    await seed_demo(engine)
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_group(replace(group, archived_at=NOW))
        start = NOW + timedelta(days=1)
        await tx.add_slot(Slot(None, group.id, start, start + timedelta(minutes=30), 1))

    async with uow.read() as tx:
        too_early = await tx.erasable_groups(NOW - timedelta(seconds=1))
        due = [g.slug for g in await tx.erasable_groups(NOW)]

    async with uow.locked() as tx:
        await tx.delete_group(group.id)
    async with uow.read() as tx:
        gone = await tx.get_group("demo")
        others = [s.group.slug for s in await tx.list_groups(EVERYTHING)]
    async with engine.connect() as connection:
        rules = (
            await connection.execute(
                select(ScheduleRuleRow.id).where(ScheduleRuleRow.group_id == group.id)
            )
        ).all()

    assert too_early == []
    assert due == ["demo"]
    assert gone is None
    assert others == ["andere-team"]
    assert rules == []


async def test_a_slot_nothing_books_neither_keeps_nor_survives_an_erased_group(
    engine: AsyncEngine,
) -> None:
    """Release audit v0.4.0 P2 (#505): purge and rollup leave slots behind; a booking blocks."""
    await seed_demo(engine)
    uow = SqlUnitOfWork(engine)
    start = NOW + timedelta(days=1)
    async with uow.locked() as tx:
        group = await tx.get_group("demo")
        other = await tx.get_group("andere-team")
        assert group is not None
        assert other is not None
        await tx.save_group(replace(group, archived_at=NOW))
        orphan = await tx.add_slot(Slot(None, group.id, start, start + timedelta(minutes=30), 1))
        kept_other = await tx.add_slot(
            Slot(None, other.id, start, start + timedelta(minutes=30), 1)
        )
    async with engine.begin() as connection:
        await connection.execute(
            insert(BookingRow).values(
                slot_id=orphan.id,
                group_id=group.id,
                status="cancelled",
                locale="nl",
                management_token_hash="h",
                management_token_salt="s",
                public_ref="ref-1",
                created_at=NOW,
            )
        )

    async with uow.read() as tx:
        blocked = await tx.erasable_groups(NOW)
    async with engine.begin() as connection:  # the purge deletes the booking, not the slot
        await connection.execute(delete(BookingRow))
    async with uow.read() as tx:
        due = [g.slug for g in await tx.erasable_groups(NOW)]
    async with uow.locked() as tx:
        await tx.delete_group(group.id)
    async with engine.connect() as connection:
        left = set((await connection.execute(select(SlotRow.id))).scalars())

    assert blocked == []
    assert due == ["demo"]
    assert left == {kept_other.id}
