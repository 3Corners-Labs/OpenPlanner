"""SQL queries of contact-center provisioning (ADR 0132 steps 2-4): the prefix and the record.

A mixin of ``SqlTransaction``, so these queries run in the caller's transaction: *Apply*
records each object it made in the same locked transaction as its audit event.
``contact_center_provisioning`` holds one prefix per organisation (unique over all of them);
``contact_center_objects`` one row per object made, with its kind, name and the platform's id.
Neither holds personal data.
"""

from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import ContactCenterObjectRow, ContactCenterProvisioningRow
from app.domain.contact_center_provisioning import ObjectKind, ProvisionedObject


class ContactCenterObjectQueries:
    """The provisioning part of ``SqlTransaction``; needs ``self._session``."""

    _session: AsyncSession

    async def provisioning_prefix(self, organisation_id: int) -> str | None:
        """Return the organisation's stored prefix, or ``None``."""
        row = await self._session.get(ContactCenterProvisioningRow, organisation_id)
        return row.prefix if row is not None else None

    async def provisioning_prefixes(self) -> dict[int, str]:
        """Return every stored prefix by organisation id."""
        rows = await self._session.scalars(select(ContactCenterProvisioningRow))
        return {row.organisation_id: row.prefix for row in rows}

    async def save_provisioning_prefix(
        self, organisation_id: int, prefix: str, now: datetime
    ) -> None:
        """Store the organisation's prefix at ``now``, replacing the one it had."""
        row = await self._session.get(ContactCenterProvisioningRow, organisation_id)
        if row is None:
            self._session.add(
                ContactCenterProvisioningRow(
                    organisation_id=organisation_id, prefix=prefix, updated_at=now
                )
            )
        else:
            row.prefix, row.updated_at = prefix, now
        await self._session.flush()

    async def provisioned_objects(self, organisation_id: int) -> list[ProvisionedObject]:
        """Return the objects made for the organisation, oldest first."""
        rows = await self._session.scalars(
            select(ContactCenterObjectRow)
            .where(ContactCenterObjectRow.organisation_id == organisation_id)
            .order_by(ContactCenterObjectRow.id)
        )
        return [
            ProvisionedObject(ObjectKind(row.kind), row.name, row.platform_id, row.created_at)
            for row in rows
        ]

    async def add_provisioned_object(self, organisation_id: int, item: ProvisionedObject) -> None:
        """Record one object made for the organisation."""
        self._session.add(
            ContactCenterObjectRow(
                organisation_id=organisation_id,
                kind=item.kind.value,
                name=item.name,
                platform_id=item.platform_id,
                created_at=item.created_at,
            )
        )
        await self._session.flush()

    async def drop_provisioned_object(
        self, organisation_id: int, kind: ObjectKind, platform_id: str
    ) -> None:
        """Drop the record of one object *Remove* deleted, or found gone (ADR 0132 step 4)."""
        await self._session.execute(
            delete(ContactCenterObjectRow).where(
                ContactCenterObjectRow.organisation_id == organisation_id,
                ContactCenterObjectRow.kind == kind.value,
                ContactCenterObjectRow.platform_id == platform_id,
            )
        )
        await self._session.flush()
