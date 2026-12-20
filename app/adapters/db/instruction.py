"""The instruction files of the test call, in SQL (ADR 0136 step 2).

``InstructionQueries`` is the part of ``SqlTransaction`` that reads and writes
``organisation_instruction``. A video is read by range (``substr``) so that a player seeking
through it does not load the whole file for every request.
"""

from typing import Protocol

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import OrganisationInstructionRow, OrganisationRow
from app.domain.instruction import InstructionFile, InstructionKind, InstructionRef


class _Transaction(Protocol):
    """What these queries need from ``SqlTransaction``."""

    _session: AsyncSession


def instruction_row(organisation_id: int, file: InstructionFile) -> OrganisationInstructionRow:
    """Return the row that stores ``file`` for organisation ``organisation_id``."""
    return OrganisationInstructionRow(
        organisation_id=organisation_id,
        locale=file.locale,
        kind=file.kind,
        media_type=file.media_type,
        digest=file.digest,
        data=file.data,
    )


def _of(organisation_slug: str, locale: str, kind: InstructionKind) -> tuple[object, ...]:
    """Return the conditions that pick one file of the organisation with ``organisation_slug``."""
    return (
        OrganisationRow.slug == organisation_slug,
        OrganisationInstructionRow.locale == locale,
        OrganisationInstructionRow.kind == kind,
    )


class InstructionQueries:
    """The instruction part of ``SqlTransaction``."""

    async def get_instruction_file(
        self: _Transaction, organisation_slug: str, locale: str, kind: InstructionKind
    ) -> InstructionFile | None:
        """Return the organisation's instruction file of ``kind`` in ``locale``, if it has one."""
        found = (
            await self._session.execute(
                select(OrganisationInstructionRow.media_type, OrganisationInstructionRow.data)
                .join(
                    OrganisationRow,
                    OrganisationInstructionRow.organisation_id == OrganisationRow.id,
                )
                .where(*_of(organisation_slug, locale, kind))  # type: ignore[arg-type]
            )
        ).first()
        return InstructionFile(locale, kind, found.media_type, found.data) if found else None

    async def get_instruction_ref(
        self: _Transaction, organisation_slug: str, locale: str, kind: InstructionKind
    ) -> InstructionRef | None:
        """Return the type, digest and size of one instruction file without reading its bytes."""
        found = (
            await self._session.execute(
                select(
                    OrganisationInstructionRow.media_type,
                    OrganisationInstructionRow.digest,
                    func.length(OrganisationInstructionRow.data).label("size"),
                )
                .join(
                    OrganisationRow,
                    OrganisationInstructionRow.organisation_id == OrganisationRow.id,
                )
                .where(*_of(organisation_slug, locale, kind))  # type: ignore[arg-type]
            )
        ).first()
        if found is None:
            return None
        return InstructionRef(locale, kind, found.media_type, found.digest, found.size)

    async def read_instruction_range(
        self: _Transaction,
        organisation_slug: str,
        locale: str,
        kind: InstructionKind,
        digest: str,
        first: int,
        last: int,
    ) -> bytes:
        """Return bytes ``first`` to ``last`` (inclusive) of the file with ``digest``, or empty."""
        found = await self._session.scalar(
            select(func.substr(OrganisationInstructionRow.data, first + 1, last - first + 1))
            .join(OrganisationRow, OrganisationInstructionRow.organisation_id == OrganisationRow.id)
            .where(
                *_of(organisation_slug, locale, kind),  # type: ignore[arg-type]
                OrganisationInstructionRow.digest == digest,
            )
        )
        return bytes(found) if found is not None else b""

    async def list_instruction(
        self: _Transaction, organisation_slug: str
    ) -> tuple[InstructionRef, ...]:
        """Return the references of the organisation's instruction files, by language and kind."""
        rows = await self._session.execute(
            select(
                OrganisationInstructionRow.locale,
                OrganisationInstructionRow.kind,
                OrganisationInstructionRow.media_type,
                OrganisationInstructionRow.digest,
                func.length(OrganisationInstructionRow.data).label("size"),
            )
            .join(OrganisationRow, OrganisationInstructionRow.organisation_id == OrganisationRow.id)
            .where(OrganisationRow.slug == organisation_slug)
            .order_by(OrganisationInstructionRow.locale, OrganisationInstructionRow.kind)
        )
        return tuple(
            InstructionRef(
                row.locale, InstructionKind(row.kind), row.media_type, row.digest, row.size
            )
            for row in rows
        )

    async def save_instruction_file(
        self: _Transaction, organisation_id: int, file: InstructionFile
    ) -> None:
        """Store the instruction file, replacing the one of its language and kind."""
        await InstructionQueries.remove_instruction_file(
            self, organisation_id, file.locale, file.kind
        )
        self._session.add(instruction_row(organisation_id, file))

    async def remove_instruction_file(
        self: _Transaction, organisation_id: int, locale: str, kind: InstructionKind
    ) -> bool:
        """Remove the instruction file of ``kind`` in ``locale``; ``False`` when there was none."""
        result = await self._session.execute(
            delete(OrganisationInstructionRow).where(
                OrganisationInstructionRow.organisation_id == organisation_id,
                OrganisationInstructionRow.locale == locale,
                OrganisationInstructionRow.kind == kind,
            )
        )
        return bool(getattr(result, "rowcount", 0))
