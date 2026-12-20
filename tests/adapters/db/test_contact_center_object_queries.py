"""The prefix and the record of provisioning in SQL (ADR 0132 step 2): one prefix per organisation,
unique over all of them, and one row per object made."""

from datetime import timedelta

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters.db.models import OrganisationRow
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.contact_center_provisioning import ObjectKind, ProvisionedObject
from tests.support.domain import NOW


async def organisations(engine: AsyncEngine) -> tuple[int, int]:
    async with AsyncSession(engine) as session, session.begin():
        acme, demo = (
            OrganisationRow(name="Acme", slug="acme"),
            OrganisationRow(name="Demo", slug="demo"),
        )
        session.add_all([acme, demo])
        await session.flush()
        return acme.id, demo.id


async def test_a_prefix_is_stored_replaced_and_listed(engine: AsyncEngine) -> None:
    acme, demo = await organisations(engine)
    uow = SqlUnitOfWork(engine)
    async with uow.read() as tx:
        assert await tx.provisioning_prefix(acme) is None
    async with uow.locked() as tx:
        await tx.save_provisioning_prefix(acme, "ACME", NOW)
        await tx.save_provisioning_prefix(demo, "DEMO", NOW)
    async with uow.locked() as tx:
        await tx.save_provisioning_prefix(acme, "ACME_2", NOW + timedelta(minutes=1))

    async with uow.read() as tx:
        assert await tx.provisioning_prefix(acme) == "ACME_2"
        assert await tx.provisioning_prefixes() == {acme: "ACME_2", demo: "DEMO"}


async def test_two_organisations_never_hold_the_same_prefix(engine: AsyncEngine) -> None:
    acme, demo = await organisations(engine)
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.save_provisioning_prefix(acme, "DEMO", NOW)

    with pytest.raises(IntegrityError):
        async with uow.locked() as tx:
            await tx.save_provisioning_prefix(demo, "DEMO", NOW)


async def test_the_objects_made_are_recorded_per_organisation_oldest_first(
    engine: AsyncEngine,
) -> None:
    acme, demo = await organisations(engine)
    uow = SqlUnitOfWork(engine)
    first = ProvisionedObject(ObjectKind.SKILL, "ACME_intake", "s-1", NOW)
    second = ProvisionedObject(ObjectKind.TEAM, "ACME_balie", "t-1", NOW + timedelta(seconds=1))
    async with uow.locked() as tx:
        await tx.add_provisioned_object(acme, first)
        await tx.add_provisioned_object(acme, second)
        await tx.add_provisioned_object(demo, ProvisionedObject(ObjectKind.SITE, "DEMO", "x", NOW))

    async with uow.read() as tx:
        assert await tx.provisioned_objects(acme) == [first, second]
        assert [o.name for o in await tx.provisioned_objects(demo)] == ["DEMO"]
