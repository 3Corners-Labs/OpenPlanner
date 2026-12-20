"""Routing and task ids read from their new places first, old columns kept in step (ADR 0116)."""

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.jobs import SqlJobQueue
from app.adapters.db.models import BookingRow, GroupContactCenterRow, GroupRow, JobRow
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.contact_center import ContactCenterKind, ContactCenterTaskRef, TaskKind
from app.domain.job_plan import JobType, PlannedJob, stored_job_values
from app.domain.services import BookingService
from tests.fakes.clock import FixedClock
from tests.support.domain import NOW, TEST_TOKEN_KEY, book, webex_routing
from tests.support.seed_rows import seed_group

WEBEX_CC = ContactCenterKind.WEBEX_CC
ROUTING = webex_routing("openplanner@example.biz", "openplanner-video", "team-1")


async def _columns(engine: AsyncEngine) -> tuple[object, ...]:
    async with engine.connect() as connection:
        old = (
            await connection.execute(
                select(
                    GroupRow.wxcc_business_address,
                    GroupRow.wxcc_channel,
                    GroupRow.wxcc_routing_value,
                )
            )
        ).one()
        new = (
            await connection.execute(
                select(
                    GroupContactCenterRow.kind,
                    GroupContactCenterRow.routing_value,
                    GroupContactCenterRow.attributes,
                )
            )
        ).one_or_none()
    return tuple(old), tuple(new) if new else None


async def test_a_saved_routing_is_written_to_both_places_and_read_back(
    engine: AsyncEngine,
) -> None:
    await seed_group(engine, slug="balie")
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        group = await tx.get_group("balie")
        assert group is not None
        assert group.contact_center is None
        await tx.save_group(replace(group, contact_center=ROUTING))

    async with uow.read() as tx:
        stored = await tx.get_group("balie")
        summary = await tx.get_group_summary("balie")
    assert stored is not None
    assert stored.contact_center == ROUTING
    assert summary is not None
    assert summary.group.contact_center == ROUTING
    assert await _columns(engine) == (
        ("openplanner@example.biz", "openplanner-video", "team-1"),
        (
            "webex_cc",
            "team-1",
            '{"business_address":"openplanner@example.biz","channel":"openplanner-video"}',
        ),
    )


async def test_removing_the_routing_empties_both_places(engine: AsyncEngine) -> None:
    await seed_group(engine, slug="balie")
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        group = await tx.get_group("balie")
        assert group is not None
        await tx.save_group(replace(group, contact_center=ROUTING))
    async with uow.locked() as tx:
        group = await tx.get_group("balie")
        assert group is not None
        await tx.save_group(replace(group, contact_center=None))

    assert await _columns(engine) == ((None, None, None), None)
    async with uow.read() as tx:
        stored = await tx.get_group("balie")
    assert stored is not None
    assert stored.contact_center is None


async def test_a_group_written_by_the_previous_minor_reads_from_the_old_columns(
    engine: AsyncEngine,
) -> None:
    await seed_group(engine, slug="balie")
    async with engine.begin() as connection:
        await connection.execute(
            update(GroupRow).values(
                wxcc_business_address="openplanner@example.biz", wxcc_channel="openplanner-video"
            )
        )

    async with SqlUnitOfWork(engine).read() as tx:
        group = await tx.get_group("balie")
    assert group is not None
    assert group.contact_center == webex_routing("openplanner@example.biz", "openplanner-video")
    assert group.dispatch_enabled


async def test_for_a_wxcc_group_the_new_place_wins_over_the_old_columns(
    engine: AsyncEngine,
) -> None:
    """ADR 0116 §5, the second step: read the new place first, the old columns only as fallback.

    The previous image writes both places on every save, so a difference between them is a
    copy that was not refreshed; the new place is the one this minor trusts.
    """
    await seed_group(engine, slug="balie")
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        group = await tx.get_group("balie")
        assert group is not None
        await tx.save_group(replace(group, contact_center=ROUTING))
    async with engine.begin() as connection:
        await connection.execute(
            update(GroupRow).values(wxcc_channel="other-channel", wxcc_routing_value=None)
        )

    async with uow.read() as tx:
        stored = await tx.get_group("balie")
    assert stored is not None
    assert stored.contact_center == ROUTING


async def _booking_with_task(engine: AsyncEngine) -> tuple[SqlUnitOfWork, int]:
    await seed_group(engine, slug="balie")
    uow = SqlUnitOfWork(engine)
    receipt = await book(BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0))
    booking_id = receipt.booking.id or 0
    async with uow.locked() as tx:
        await tx.save_task(booking_id, ContactCenterTaskRef("task-new", WEBEX_CC))
    return uow, booking_id


async def test_a_task_is_stored_in_both_columns_and_an_old_one_still_found(
    engine: AsyncEngine,
) -> None:
    uow, booking_id = await _booking_with_task(engine)
    async with engine.connect() as connection:
        row = (
            await connection.execute(
                select(
                    BookingRow.contact_center_task_id,
                    BookingRow.contact_center_kind,
                    BookingRow.wxcc_task_id,
                ).where(BookingRow.id == booking_id)
            )
        ).one()
    assert tuple(row) == ("task-new", "webex_cc", "task-new")

    # A row the previous minor wrote has the old column only.
    async with engine.begin() as connection:
        await connection.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(contact_center_task_id=None, contact_center_kind=None, wxcc_task_id="t-old")
        )
    async with uow.read() as tx:
        found = await tx.get_booking_by_task("t-old", WEBEX_CC)
    assert found is not None
    assert found.contact_center_task == ContactCenterTaskRef("t-old", WEBEX_CC)


async def test_a_task_emptied_in_both_columns_leaves_no_task_behind(engine: AsyncEngine) -> None:
    """The previous minor's purge empties both task columns (``privacy.PURGED_FIELDS``)."""
    uow, booking_id = await _booking_with_task(engine)
    async with engine.begin() as connection:
        await connection.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(
                wxcc_task_id=None,
                contact_center_task_id=None,
                first_name=None,
                last_name=None,
                email=None,
                phone=None,
                guest_join_url=None,
                host_join_url=None,
                pii_purged_at=NOW,
            )
        )

    async with uow.read() as tx:
        booking = await tx.get_booking(booking_id)
        found = await tx.get_booking_by_task("task-new", WEBEX_CC)
        rollable = await tx.find_rollable(NOW + timedelta(days=1), 0, 10)
    assert booking is not None
    assert booking.contact_center_task is None
    assert found is None
    [row] = rollable
    assert not row.holds_data


async def test_a_task_left_in_one_column_still_counts_as_held_data(engine: AsyncEngine) -> None:
    """Either column holds the task id, so either one keeps the rollup from dropping the row."""
    uow, booking_id = await _booking_with_task(engine)
    async with engine.begin() as connection:
        await connection.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(
                wxcc_task_id=None,
                first_name=None,
                last_name=None,
                email=None,
                phone=None,
                guest_join_url=None,
                host_join_url=None,
                pii_purged_at=NOW,
            )
        )
    async with uow.read() as tx:
        rollable = await tx.find_rollable(NOW + timedelta(days=1), 0, 10)
    [row] = rollable
    assert row.holds_data


async def test_for_a_wxcc_task_the_new_column_wins_over_the_old_one(
    engine: AsyncEngine,
) -> None:
    """Both columns filled and different, kind ``webex_cc``: the new one counts (ADR 0116 §5)."""
    uow, booking_id = await _booking_with_task(engine)
    async with engine.begin() as connection:
        await connection.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(contact_center_task_id="t-new", wxcc_task_id="t-wxcc")
        )
    async with uow.read() as tx:
        assert await tx.get_booking_by_task("t-wxcc", WEBEX_CC) is None
        found = await tx.get_booking_by_task("t-new", WEBEX_CC)
        booking = await tx.get_booking(booking_id)
    assert found is not None
    assert found.contact_center_task == ContactCenterTaskRef("t-new", WEBEX_CC)
    assert booking is not None
    assert booking.contact_center_task == ContactCenterTaskRef("t-new", WEBEX_CC)


async def test_a_dispatch_job_is_written_under_the_new_value(engine: AsyncEngine) -> None:
    uow, booking_id = await _booking_with_task(engine)
    async with uow.locked() as tx:
        await tx.add_jobs(booking_id, [PlannedJob(JobType.DISPATCH_CONTACT_CENTER_TASK, NOW, None)])
    async with engine.connect() as connection:
        types = set(
            (await connection.execute(select(JobRow.type).where(JobRow.booking_id == booking_id)))
            .scalars()
            .all()
        )
    assert "dispatch_contact_center_task" in types
    assert "dispatch_wxcc_task" not in types


async def _legacy_dispatch_job(engine: AsyncEngine, booking_id: int) -> None:
    """Insert a pending dispatch job as the previous minor, or a rolled-back image, writes it."""
    async with engine.begin() as connection:
        await connection.execute(
            JobRow.__table__.insert().values(
                booking_id=booking_id, type="dispatch_wxcc_task", run_at=NOW, status="pending"
            )
        )


async def test_a_pending_job_under_the_old_value_is_still_read_claimed_and_deleted(
    engine: AsyncEngine,
) -> None:
    """ADR 0116 §5: read both. Every query by type matches the value the previous minor wrote."""
    uow, booking_id = await _booking_with_task(engine)
    await _legacy_dispatch_job(engine, booking_id)
    member = JobType.DISPATCH_CONTACT_CENTER_TASK

    async with uow.read() as tx:
        assert member in {j.type for j in await tx.get_booking_jobs(booking_id)}
    async with uow.locked() as tx:
        assert await tx.claim_booking_job(booking_id, member, NOW)
        await tx.finish_booking_job(booking_id, member, done=False)
    [claimed] = await SqlJobQueue(engine).claim_due(NOW, {member}, set())
    assert claimed.type is member
    assert claimed.booking_id == booking_id

    await _legacy_dispatch_job(engine, booking_id)
    async with uow.locked() as tx:
        await tx.delete_pending_jobs(booking_id, {member})
    async with engine.connect() as connection:
        left = (
            await connection.execute(
                select(JobRow.type).where(
                    JobRow.booking_id == booking_id,
                    JobRow.status == "pending",
                    JobRow.type.in_(stored_job_values([member])),
                )
            )
        ).all()
    assert left == []


async def test_a_task_id_is_found_only_at_its_own_platform(engine: AsyncEngine) -> None:
    """ADR 0032 point 6: a row whose task is at another platform is not a WxCC task."""
    uow, booking_id = await _booking_with_task(engine)
    async with engine.begin() as connection:
        await connection.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(
                wxcc_task_id=None, contact_center_task_id="t-1", contact_center_kind="elsewhere"
            )
        )
    async with uow.read() as tx:
        assert await tx.get_booking_by_task("t-1", WEBEX_CC) is None


async def test_a_routings_task_kind_is_stored_and_read_back_with_its_defaults(
    engine: AsyncEngine,
) -> None:
    """ADR 0123 step 7a: the kind lives in ``group_contact_center.task_kind``, default form."""
    await seed_group(engine, slug="balie")
    uow = SqlUnitOfWork(engine)
    conversation = webex_routing("openplanner@example.biz", "chat", task_kind=TaskKind.CONVERSATION)
    async with uow.locked() as tx:
        group = await tx.get_group("balie")
        assert group is not None
        await tx.save_group(replace(group, contact_center=ROUTING))
    async with engine.connect() as connection:
        default = (await connection.execute(select(GroupContactCenterRow.task_kind))).scalar_one()
    async with uow.locked() as tx:
        group = await tx.get_group("balie")
        assert group is not None
        await tx.save_group(replace(group, contact_center=conversation))

    async with uow.read() as tx:
        stored = await tx.get_group("balie")
    async with engine.connect() as connection:
        column = (await connection.execute(select(GroupContactCenterRow.task_kind))).scalar_one()
    assert default == "form"
    assert column == "conversation"
    assert stored is not None
    assert stored.contact_center == conversation


async def test_a_task_keeps_the_kind_it_was_created_with(engine: AsyncEngine) -> None:
    uow, booking_id = await _booking_with_task(engine)  # saved without a kind: a form

    async with uow.read() as tx:
        first = await tx.get_booking(booking_id)
    async with uow.locked() as tx:
        await tx.save_task(
            booking_id, ContactCenterTaskRef("task-2", WEBEX_CC, TaskKind.CONVERSATION)
        )
    async with uow.read() as tx:
        second = await tx.get_booking(booking_id)
    async with engine.connect() as connection:
        column = (
            await connection.execute(select(BookingRow.contact_center_task_kind))
        ).scalar_one()

    assert first is not None
    assert first.contact_center_task is not None
    assert first.contact_center_task.task_kind is TaskKind.FORM
    assert second is not None
    assert second.contact_center_task == ContactCenterTaskRef(
        "task-2", WEBEX_CC, TaskKind.CONVERSATION
    )
    assert column == "conversation"


async def test_a_stored_task_cannot_lose_its_kind(engine: AsyncEngine) -> None:
    """ADR 0123 point 8, migration 0122: a task made before the kind existed was given ``form``;
    from then on the database refuses a task id without its kind (one task, of one kind)."""
    uow, booking_id = await _booking_with_task(engine)
    with pytest.raises(IntegrityError, match="ck_bookings_task_kind"):
        async with engine.begin() as connection:
            await connection.execute(update(BookingRow).values(contact_center_task_kind=None))

    async with uow.read() as tx:
        booking = await tx.get_booking(booking_id)

    assert booking is not None
    assert booking.contact_center_task is not None
    assert booking.contact_center_task.task_kind is TaskKind.FORM


async def test_the_kind_a_create_is_tried_as_is_stored_in_its_own_column(
    engine: AsyncEngine,
) -> None:
    """ADR 0123 step 7a: adoption reads the attempt's column; the task's own kind is not touched."""
    uow, booking_id = await _booking_with_task(engine)  # a stored form task
    async with uow.locked() as tx:
        await tx.save_task_attempt(booking_id, TaskKind.CONVERSATION)

    async with uow.read() as tx:
        booking = await tx.get_booking(booking_id)
    async with engine.connect() as connection:
        columns = (
            await connection.execute(
                select(BookingRow.contact_center_task_kind, BookingRow.contact_center_attempt_kind)
            )
        ).one()

    assert booking is not None
    assert booking.attempted_task_kind is TaskKind.CONVERSATION
    assert booking.contact_center_task is not None
    assert booking.contact_center_task.task_kind is TaskKind.FORM  # not relabelled by an attempt
    assert tuple(columns) == ("form", "conversation")


async def test_storing_a_task_clears_the_attempt_and_clearing_it_leaves_the_task(
    engine: AsyncEngine,
) -> None:
    uow, booking_id = await _booking_with_task(engine)
    async with uow.locked() as tx:
        await tx.save_task_attempt(booking_id, TaskKind.CONVERSATION)
        await tx.save_task(
            booking_id, ContactCenterTaskRef("task-2", WEBEX_CC, TaskKind.CONVERSATION)
        )
    async with engine.connect() as connection:
        stored = (await connection.execute(select(BookingRow.contact_center_attempt_kind))).scalar()
    assert stored is None  # the create was answered: nothing left to adopt

    async with uow.locked() as tx:
        await tx.save_task_attempt(booking_id, TaskKind.CONVERSATION)
        await tx.save_task_attempt(booking_id, None)  # a final failure
    async with uow.read() as tx:
        booking = await tx.get_booking(booking_id)

    assert booking is not None
    assert booking.attempted_task_kind is None  # no create pending
    assert booking.contact_center_task == ContactCenterTaskRef(
        "task-2", WEBEX_CC, TaskKind.CONVERSATION
    )


async def test_a_late_task_is_attached_only_to_a_booking_that_holds_none(
    engine: AsyncEngine,
) -> None:
    """ADR 0123 point 8: two connections that both read the booking without a task each try to
    attach a late task; the conditional write lets the first win and refuses the second, so a
    stale read never replaces a task the booking already holds."""
    await seed_group(engine, slug="balie")
    first, second = SqlUnitOfWork(engine), SqlUnitOfWork(engine)
    receipt = await book(BookingService(first, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0))
    booking_id = receipt.booking.id or 0
    async with first.read() as tx, second.read() as other:  # both see no task
        seen = await tx.get_booking(booking_id), await other.get_booking(booking_id)
    assert all(b is not None and b.contact_center_task is None for b in seen)

    async with first.locked() as tx:
        won = await tx.attach_task(booking_id, ContactCenterTaskRef("late-1", WEBEX_CC))
    async with second.locked() as tx:
        lost = await tx.attach_task(
            booking_id, ContactCenterTaskRef("late-2", WEBEX_CC, TaskKind.CONVERSATION)
        )

    async with first.read() as tx:
        booking = await tx.get_booking(booking_id)
    assert (won, lost) == (True, False)
    assert booking is not None
    assert booking.contact_center_task == ContactCenterTaskRef("late-1", WEBEX_CC)
