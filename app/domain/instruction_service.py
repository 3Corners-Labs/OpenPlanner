"""The instruction of the test call: show it to participants, let admins keep it (ADR 0136).

Participants read the files without authorisation (the instruction is public, like the logo).
Changing it needs ``branding.manage`` on the organisation, the right for what participants see,
and every change is audited in the same transaction with the language and kind, never the content.

    languages / file                    participants, no authorisation
    set_file / remove_file              branding.manage, organisation level
"""

from collections.abc import Callable

from app.domain.admin import AdminService, record_change, require
from app.domain.authorization import Permission, Principal
from app.domain.errors import DomainError, ErrorCode
from app.domain.instruction import (
    INSTRUCTION_LOCALES,
    Instruction,
    InstructionFile,
    InstructionKind,
    InstructionRef,
)
from app.domain.organisations import organisation_by_slug
from app.domain.ports import Clock, Transaction, UnitOfWork


class InstructionService:
    """Application service for the instruction of an organisation's test call.

    Args:
        uow: Opens database transactions.
        clock: Current time, for audit events.
        admin: Authorises changes and audits refusals.
        max_video_bytes: Returns the largest video, the live ``max_instruction_video_bytes``.
    """

    def __init__(
        self, uow: UnitOfWork, clock: Clock, admin: AdminService, max_video_bytes: Callable[[], int]
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._max_video_bytes = max_video_bytes

    @property
    def max_video_bytes(self) -> int:
        """The largest video the service keeps now."""
        return self._max_video_bytes()

    async def languages(self, slug: str) -> tuple[Instruction, ...]:
        """Return what is stored for each language of the instruction, in the order of the locales.

        Raises:
            DomainError: ``organisation_not_found``.
        """
        async with self._uow.read() as tx:
            await organisation_by_slug(tx, slug)
            refs = await tx.list_instruction(slug)
        return tuple(
            Instruction(locale, tuple(ref for ref in refs if ref.locale == locale))
            for locale in INSTRUCTION_LOCALES
        )

    async def file(self, slug: str, locale: str, kind: InstructionKind) -> InstructionFile | None:
        """Return one file of the instruction of the organisation with ``slug``, if it has it."""
        async with self._uow.read() as tx:
            return await tx.get_instruction_file(slug, locale, kind)

    async def ref(self, slug: str, locale: str, kind: InstructionKind) -> InstructionRef | None:
        """Return type, digest and size of one file of the instruction, if it is stored."""
        async with self._uow.read() as tx:
            return await tx.get_instruction_ref(slug, locale, kind)

    async def read_range(
        self, slug: str, locale: str, kind: InstructionKind, digest: str, first: int, last: int
    ) -> bytes:
        """Return bytes ``first`` to ``last`` (inclusive) of the file with ``digest``, or empty."""
        async with self._uow.read() as tx:
            return await tx.read_instruction_range(slug, locale, kind, digest, first, last)

    async def set_file(
        self, principal: Principal, slug: str, locale: str, kind: InstructionKind, data: bytes
    ) -> None:
        """Validate and store a file of the instruction, replacing the one of its language and kind.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``, or
                ``invalid_configuration`` with ``locale`` or ``instruction_<kind>``.
        """
        await self._authorize(principal, slug)
        file = InstructionFile.from_upload(locale, kind, data, self.max_video_bytes)
        async with self._uow.locked() as tx:
            organisation = await organisation_by_slug(tx, slug)
            await tx.save_instruction_file(organisation.id, file)
            await self._audit(tx, principal, slug, f"instruction.{locale}.{kind}")

    async def remove_file(
        self, principal: Principal, slug: str, locale: str, kind: InstructionKind
    ) -> None:
        """Remove a file of the instruction; the language then shows the text instruction.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or ``invalid_configuration``
                with ``locale``.
        """
        await self._authorize(principal, slug)
        if locale not in INSTRUCTION_LOCALES:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "locale")
        async with self._uow.locked() as tx:
            organisation = await organisation_by_slug(tx, slug)
            if await tx.remove_instruction_file(organisation.id, locale, kind):
                await self._audit(tx, principal, slug, f"instruction.{locale}.{kind}.remove")

    async def _authorize(self, principal: Principal, slug: str) -> None:
        """Raise ``not_permitted`` unless the matrix grants ``branding.manage`` on ``slug``."""
        require(
            await self._admin.authorize(
                principal, Permission.BRANDING_MANAGE, organisation_slug=slug
            )
        )

    async def _audit(self, tx: Transaction, principal: Principal, slug: str, detail: str) -> None:
        """Record a change of the instruction of organisation ``slug``."""
        await record_change(
            tx, self._clock.now(), principal, Permission.BRANDING_MANAGE, slug, None, detail
        )
