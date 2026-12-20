"""The second lock of ADR 0138 point 6 in the SQL adapter: every row against the tenant context.

The demo seed has two organisations: ``demo`` (id 1, group ``demo``) and ``andere`` (id 2,
group ``andere-team``). Each test reads or writes across them with a filter left out on
purpose, the way a missed ``Scope`` filter would, and expects the lock to refuse it.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import (
    bindparam,
    delete,
    exists,
    func,
    insert,
    select,
    text,
    union_all,
    update,
)
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.sql.selectable import ScalarSelect

from app.adapters.db.models import (
    ClosureNoticeRow,
    ClosureRow,
    GroupRow,
    OrganisationRow,
    PlatformSettingRow,
)
from app.adapters.db.seed import seed_demo
from app.adapters.db.tenant_lock import TENANT_LINKS, UNLINKED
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


async def test_an_unfiltered_aggregate_or_grouping_is_refused(seeded: AsyncEngine) -> None:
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


async def test_a_table_of_the_installation_is_read_in_any_context(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO) as guard:
        async with AsyncSession(seeded) as session:
            await session.execute(select(PlatformSettingRow))

    assert guard.breaches == []


async def test_a_subquery_or_cte_in_the_from_is_checked(seeded: AsyncEngine) -> None:
    own = select(ClosureRow.group_id).where(ClosureRow.group_id == 1).subquery()
    every = select(ClosureRow.group_id).subquery()
    union = union_all(select(ClosureRow.id), select(ClosureRow.id)).subquery()
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            kept = (await session.execute(select(own.c.group_id))).scalars().all()
            for query in (
                select(every.c.group_id),
                select(func.count()).select_from(union),
                select(select(ClosureRow.id).cte().c.id),
            ):
                with pytest.raises(TenantBoundaryError):
                    await session.execute(query)

    assert kept == [1]


async def test_a_subquery_in_the_columns_or_the_where_is_checked(seeded: AsyncEngine) -> None:
    def notices(closure: int | None) -> ScalarSelect[int]:
        query = select(func.count()).select_from(ClosureNoticeRow)
        if closure is not None:
            query = query.where(ClosureNoticeRow.closure_id == closure)
        return query.scalar_subquery()

    own_group = select(GroupRow.slug).where(GroupRow.id == 1)
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            kept = (await session.execute(own_group.add_columns(notices(1)))).all()
            with pytest.raises(TenantBoundaryError):
                await session.execute(own_group.add_columns(notices(None)))
            with pytest.raises(TenantBoundaryError):
                await session.execute(own_group.where(exists().where(ClosureRow.group_id == 2)))
            with pytest.raises(TenantBoundaryError):
                await session.execute(own_group.where(GroupRow.id.in_(select(ClosureRow.group_id))))

    assert kept == [("demo", 1)]


async def test_distinct_rows_with_a_limit_are_checked_over_every_row(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.execute(select(ClosureRow.starts_at).distinct().limit(1))


async def test_deleting_a_row_of_another_organisation_is_refused(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with platform_work():
                closure = await session.get(ClosureNoticeRow, (2, "nl"))
            assert closure is not None
            await session.delete(closure)
            with pytest.raises(TenantBoundaryError) as refused:
                await session.commit()

    assert refused.value.breach.table == "closure_notices"
    async with AsyncSession(seeded) as session:
        assert await session.scalar(select(func.count()).select_from(ClosureNoticeRow)) == 2


async def test_text_sql_is_refused_in_a_request(seeded: AsyncEngine) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError) as refused:
                await session.execute(text("SELECT slug FROM groups"))

    assert refused.value.breach.table == "text"


async def test_an_update_with_a_list_of_parameters_is_checked_per_row(
    seeded: AsyncEngine,
) -> None:
    table = ClosureRow.__table__
    statement = update(table).where(table.c.id == bindparam("cid")).values(ends_at=AT)
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            async with session.begin():
                await session.execute(statement, [{"cid": 1}])
            with pytest.raises(TenantBoundaryError):
                async with session.begin():
                    await session.execute(statement, [{"cid": 1}, {"cid": 2}])

    async with AsyncSession(seeded) as session:
        ends = dict((await session.execute(select(ClosureRow.id, ClosureRow.ends_at))).all())
    assert ends == {1: AT, 2: None}


async def test_a_correlated_subquery_does_not_hide_the_outer_rows(seeded: AsyncEngine) -> None:
    statement = (
        select(ClosureNoticeRow.text)
        .join(GroupRow, GroupRow.slug != ClosureNoticeRow.locale)
        .where(GroupRow.organisation_id == DEMO)
        .where(exists().where(ClosureRow.group_id == GroupRow.id))
    )
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError) as refused:
                await session.execute(statement)

    assert refused.value.breach.table == "closure_notices"


async def test_a_grouped_select_with_a_correlated_subquery_is_read(seeded: AsyncEngine) -> None:
    statement = (
        select(GroupRow.organisation_id, func.count())
        .where(GroupRow.organisation_id == DEMO)
        .where(exists().where(ClosureRow.group_id == GroupRow.id))
        .group_by(GroupRow.organisation_id)
    )
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            rows = (await session.execute(statement)).all()

    assert [tuple(row) for row in rows] == [(DEMO, 1)]


async def test_an_autoflush_inside_platform_work_is_checked_for_the_request(
    seeded: AsyncEngine,
) -> None:
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            session.add(ClosureNoticeRow(closure_id=2, locale="en", text="closed"))
            with platform_work(), pytest.raises(TenantBoundaryError):
                await session.execute(select(GroupRow.slug))
            await session.rollback()

    async with AsyncSession(seeded) as session:
        assert await session.scalar(select(func.count()).select_from(ClosureNoticeRow)) == 2


async def test_a_tenant_column_written_by_a_bound_value_is_checked(seeded: AsyncEngine) -> None:
    table = ClosureRow.__table__
    statement = update(table).where(table.c.id == 1).values(group_id=bindparam("g"))
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.execute(statement, {"g": 2})


async def test_an_insert_from_a_select_is_refused(seeded: AsyncEngine) -> None:
    table = ClosureNoticeRow.__table__
    copy = insert(table).from_select(
        ["closure_id", "locale", "text"],
        select(table.c.closure_id, func.upper(table.c.locale), table.c.text),
    )
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.execute(copy)


@pytest.mark.parametrize("shape", ["columns", "from_statement"])
async def test_text_sql_behind_a_select_is_refused(seeded: AsyncEngine, shape: str) -> None:
    raw = text("SELECT slug FROM groups")
    statement = (
        raw.columns(GroupRow.slug) if shape == "columns" else select(GroupRow).from_statement(raw)
    )
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.execute(statement)


@pytest.mark.parametrize("shape", ["scalar", "exists", "in"])
async def test_a_subquery_of_the_same_table_that_is_not_correlated_is_checked(
    seeded: AsyncEngine, shape: str
) -> None:
    other = select(GroupRow.id).where(GroupRow.slug == "andere-team")
    reads = {
        "scalar": select(GroupRow.slug, other.scalar_subquery()),
        "exists": select(GroupRow.slug).where(exists(other)),
        "in": select(GroupRow.slug).where(GroupRow.id.in_(other)),
    }[shape].where(GroupRow.organisation_id == DEMO)
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.execute(reads)


async def test_an_update_with_its_set_given_at_execute_is_checked(seeded: AsyncEngine) -> None:
    table = ClosureRow.__table__
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.execute(update(table).where(table.c.id == 1), {"group_id": 2})


async def test_an_uncorrelated_exists_is_checked_when_the_outer_select_returns_nothing(
    seeded: AsyncEngine,
) -> None:
    probe = select(GroupRow.slug).where(
        GroupRow.organisation_id == DEMO,
        GroupRow.slug == "geen",
        exists(select(ClosureNoticeRow.closure_id).where(ClosureNoticeRow.text == "gesloten")),
    )
    with tenant_scope(ONLY_DEMO):
        async with AsyncSession(seeded) as session:
            with pytest.raises(TenantBoundaryError):
                await session.execute(probe)
