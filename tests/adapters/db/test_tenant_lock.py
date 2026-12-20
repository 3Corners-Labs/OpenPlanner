"""The second lock of ADR 0138 point 6 in the SQL adapter: every row against the tenant context.

The demo seed has two organisations: ``demo`` (id 1, group ``demo``) and ``andere`` (id 2,
group ``andere-team``). Each test reads or writes across them with a filter left out on
purpose, the way a missed ``Scope`` filter would, and expects the lock to refuse it.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters.db.models import (
    ClosureNoticeRow,
    ClosureRow,
    GroupRow,
    OrganisationRow,
)
from app.adapters.db.seed import seed_demo
from app.adapters.db.tenant_lock import TENANT_LINKS, UNLINKED, shadow_of
from app.domain.errors import ErrorCode
from app.domain.tenant_context import (
    TenantBoundaryError,
    TenantContext,
    TenantKind,
    platform_work,
    tenant_scope,
)

DEMO, ANDERE = 1, 2
AT = datetime(2026, 12, 1, 9, tzinfo=UTC)
ONLY_DEMO = TenantContext.for_organisations(frozenset({"demo"}))


@pytest.fixture
async def seeded(engine: AsyncEngine) -> AsyncEngine:
    await seed_demo(engine)
    async with AsyncSession(engine) as session, session.begin():
        session.add_all(
            [
                ClosureRow(id=1, group_id=1, starts_at=AT, created_at=AT),
                ClosureRow(id=2, group_id=2, starts_at=AT, created_at=AT),
            ]
        )
        await session.flush()
        session.add_all(
            [
                ClosureNoticeRow(closure_id=1, locale="nl", text="dicht"),
                ClosureNoticeRow(closure_id=2, locale="nl", text="gesloten"),
            ]
        )
    return engine


def test_every_table_belongs_to_an_organisation_or_says_why_not() -> None:
    from app.adapters.db.base import Base

    tables = {t.name for t in Base.metadata.sorted_tables}

    assert sorted(tables - set(TENANT_LINKS) - set(UNLINKED)) == []
    assert sorted(set(TENANT_LINKS) & set(UNLINKED)) == []
    assert sorted(set(UNLINKED) - tables) == []


def test_every_table_with_personal_data_is_linked() -> None:
    for table in ("bookings", "request_personal_data", "call_messages", "booking_events"):
        assert table in TENANT_LINKS


def test_a_row_is_read_by_its_own_organisation_first() -> None:
    assert TENANT_LINKS["bookings"][0].referred == "groups"
    assert TENANT_LINKS["groups"][0].referred == "organisations"


async def test_without_a_request_or_job_nothing_is_checked(seeded: AsyncEngine) -> None:
    async with AsyncSession(seeded) as session:
        rows = (await session.execute(select(GroupRow.slug))).scalars().all()

    assert sorted(rows) == ["andere-team", "demo"]


async def test_an_unbound_context_binds_to_the_first_organisation(seeded: AsyncEngine) -> None:
    with tenant_scope() as guard:
        async with AsyncSession(seeded) as session:
            own = await session.get(GroupRow, 1)
            with pytest.raises(TenantBoundaryError) as refused:
                await session.get(GroupRow, 2)

    assert own is not None
    assert own.slug == "demo"
    assert refused.value.code is ErrorCode.TENANT_BOUNDARY
    assert refused.value.breach.table == "groups"
    assert [b.operation for b in guard.breaches] == ["read"]
    assert guard.breaches[0].kind is TenantKind.UNBOUND


async def test_a_missed_filter_on_an_entity_select_is_refused(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            filtered = (
                (await session.execute(select(GroupRow).where(GroupRow.organisation_id == DEMO)))
                .scalars()
                .all()
            )
            with pytest.raises(TenantBoundaryError):
                await session.execute(select(GroupRow))

    assert [g.slug for g in filtered] == ["demo"]


async def test_a_missed_filter_on_a_joined_column_select_is_refused(seeded: AsyncEngine) -> None:
    joined = select(GroupRow.slug, OrganisationRow.name).join(
        OrganisationRow, OrganisationRow.id == GroupRow.organisation_id
    )
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            own = (await session.execute(joined.where(OrganisationRow.slug == "demo"))).all()
            with pytest.raises(TenantBoundaryError):
                await session.execute(joined)

    assert [r.slug for r in own] == ["demo"]


async def test_a_child_row_is_checked_through_its_parent(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            own = (
                (
                    await session.execute(
                        select(ClosureNoticeRow.text).where(ClosureNoticeRow.closure_id == 1)
                    )
                )
                .scalars()
                .all()
            )
            with pytest.raises(TenantBoundaryError) as refused:
                await session.execute(
                    select(ClosureNoticeRow.text).where(ClosureNoticeRow.closure_id == 2)
                )

    assert own == ["dicht"]
    assert refused.value.breach.table == "closure_notices"


async def test_an_aggregate_counts_only_admitted_rows(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            own = await session.scalar(
                select(func.count()).select_from(ClosureRow).where(ClosureRow.group_id == 1)
            )
            with pytest.raises(TenantBoundaryError):
                await session.scalar(select(func.count()).select_from(ClosureRow))
            with pytest.raises(TenantBoundaryError):
                await session.execute(
                    select(ClosureRow.group_id, func.count()).group_by(ClosureRow.group_id)
                )

    assert own == 1


async def test_a_limit_reads_only_the_rows_it_returns(seeded: AsyncEngine) -> None:
    with tenant_scope() as guard:
        async with AsyncSession(seeded) as session:
            first = await session.scalar(
                select(OrganisationRow).order_by(OrganisationRow.id).limit(1)
            )

    assert first is not None
    assert first.slug == "demo"
    assert guard.breaches == []


async def test_an_update_or_delete_without_its_filter_is_refused_and_writes_nothing(
    seeded: AsyncEngine,
) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            async with session.begin():
                await session.execute(
                    update(ClosureRow).where(ClosureRow.group_id == 1).values(ends_at=AT)
                )
            with pytest.raises(TenantBoundaryError):
                async with session.begin():
                    await session.execute(update(ClosureRow).values(ends_at=AT))
            with pytest.raises(TenantBoundaryError):
                async with session.begin():
                    await session.execute(delete(ClosureNoticeRow))

    async with AsyncSession(seeded) as session:
        ends = dict((await session.execute(select(ClosureRow.id, ClosureRow.ends_at))).all())
        notices = await session.scalar(select(func.count()).select_from(ClosureNoticeRow))
    assert ends == {1: AT, 2: None}
    assert notices == 2


async def test_an_update_that_moves_a_row_to_another_organisation_is_refused(
    seeded: AsyncEngine,
) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                async with session.begin():
                    await session.execute(
                        update(ClosureRow).where(ClosureRow.id == 1).values(group_id=2)
                    )


async def test_an_insert_for_another_organisation_is_refused(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            async with session.begin():
                await session.execute(
                    insert(ClosureRow).values(group_id=1, starts_at=AT, created_at=AT)
                )
            with pytest.raises(TenantBoundaryError) as statement:
                async with session.begin():
                    await session.execute(
                        insert(ClosureRow).values(group_id=2, starts_at=AT, created_at=AT)
                    )
            with pytest.raises(TenantBoundaryError) as added:
                async with session.begin():
                    session.add(ClosureNoticeRow(closure_id=2, locale="en", text="closed"))

    assert statement.value.breach.operation == "write"
    assert added.value.breach.table == "closure_notices"
    async with AsyncSession(seeded) as session:
        groups = (await session.execute(select(ClosureRow.group_id))).scalars().all()
    assert sorted(groups) == [1, 1, 2]


async def test_moving_a_loaded_row_to_another_organisation_is_refused(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            async with session.begin():
                closure = await session.get(ClosureRow, 1)
            assert closure is not None
            closure.group_id = 2
            with pytest.raises(TenantBoundaryError):
                await session.commit()


async def test_platform_work_reads_every_organisation(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO) as guard:
        with platform_work():
            async with AsyncSession(seeded) as session:
                every = (await session.execute(select(GroupRow.slug))).scalars().all()
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.execute(select(GroupRow.slug))

    assert sorted(every) == ["andere-team", "demo"]
    assert len(guard.breaches) == 1


async def test_an_organisations_context_without_rows_admits_nothing(seeded: AsyncEngine) -> None:
    with tenant_scope(TenantContext.for_organisations(frozenset())):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.get(OrganisationRow, DEMO)
            rows = (await session.execute(select(GroupRow).where(GroupRow.id == 99))).all()

    assert rows == []


def test_a_select_of_unlinked_tables_has_no_shadow() -> None:
    from app.adapters.db.models import PlatformSettingRow

    assert shadow_of(select(PlatformSettingRow)) is None
    assert shadow_of(select(GroupRow)) is not None
