"""Languages: the superuser adds a language, switches it on or off and removes it (ADR 0004 §7).

``nl`` and ``en`` ship with a catalogue and cannot be changed here. Any other language is a code
with its own name; its texts are the platform's global texts of that language (step 4a), so a
language is useful from the moment it is switched on and fills up as texts are written or a
translated ``.po`` file is imported. Every change asks ``AdminService.authorize`` first and is
audited in the same transaction with the code, never a text.

    list     texts.global.manage   the languages added in the portal, switched on or off
    add      texts.global.manage   a new language, off until its texts are ready
    enable   texts.global.manage   switch a language on or off
    remove   texts.global.manage   delete a switched-off language and its texts
"""

from collections.abc import Callable, Collection, Sequence

from app.domain.admin import AdminService, record_change, require
from app.domain.authorization import Permission, Principal, Scope
from app.domain.errors import DomainError, ErrorCode
from app.domain.languages import Language, clean_autonym, clean_code
from app.domain.ports import Clock, UnitOfWork
from app.domain.scheduling import Organisation

_PERMISSION = Permission.TEXTS_GLOBAL_MANAGE


class LanguageService:
    """Application service for the languages added in the portal.

    Args:
        uow: Opens database transactions.
        clock: Current time, for audit events.
        admin: Authorises changes and audits refusals.
        shipped: The locales with a shipped catalogue; they are always served and not editable.
        name_of: The name of a language in itself for a code, ``None`` when no data is known
            for it (a language that cannot be served is refused).
        limit: How many languages may be added (``languages_max``, ADR 0042).
        on_change: Called after a change, so this process serves it at once.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        shipped: Collection[str],
        name_of: Callable[[str], str | None],
        limit: Callable[[], int],
        *,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._shipped = frozenset(shipped)
        self._name_of = name_of
        self._limit = limit
        self._on_change = on_change

    async def languages(self, principal: Principal) -> list[Language]:
        """Return the added languages, by code.

        Raises:
            DomainError: ``not_permitted``.
        """
        await self._authorize(principal)
        async with self._uow.read() as tx:
            return sorted(await tx.get_languages(), key=lambda language: language.code)

    async def add(self, principal: Principal, code: str, autonym: str) -> Language:
        """Add a language, switched off; a blank ``autonym`` takes the language's own name.

        Raises:
            DomainError: ``not_permitted``; ``invalid_configuration`` with field ``code`` (not a
                language code or one the platform has no data for), ``taken`` (already there, or
                shipped), ``autonym`` or ``limit`` (``languages_max`` reached).
        """
        await self._authorize(principal)
        cleaned = clean_code(code)
        name = self._name_of(cleaned)
        if name is None:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "code")
        language = Language(cleaned, clean_autonym(autonym.strip() or name), False)
        async with self._uow.locked() as tx:
            current = {item.code for item in await tx.get_languages()}
            if cleaned in self._shipped or cleaned in current:
                raise DomainError(ErrorCode.INVALID_CONFIGURATION, "taken")
            if len(current) >= self._limit():
                raise DomainError(ErrorCode.INVALID_CONFIGURATION, "limit")
            await tx.save_language(language)
            await record_change(
                tx, self._clock.now(), principal, _PERMISSION, None, None, f"language.add:{cleaned}"
            )
        self._announce()
        return language

    async def set_enabled(self, principal: Principal, code: str, enabled: bool) -> None:
        """Switch an added language on or off; nothing changes when it already is so.

        Raises:
            DomainError: ``not_permitted``; ``invalid_configuration`` with field ``code`` for a
                language that was not added (a shipped one included), or ``in_use`` when it is
                an organisation's default language and would be switched off.
        """
        await self._authorize(principal)
        async with self._uow.locked() as tx:
            language = self._find(await tx.get_languages(), code)
            if language.enabled == enabled:
                return
            if not enabled:
                self._refuse_when_a_default(
                    await tx.list_organisations(Scope(everything=True)), language.code
                )
            await tx.save_language(Language(language.code, language.autonym, enabled))
            verb = "enable" if enabled else "disable"
            await record_change(
                tx,
                self._clock.now(),
                principal,
                _PERMISSION,
                None,
                None,
                f"language.{verb}:{language.code}",
            )
        self._announce()

    async def remove(self, principal: Principal, code: str) -> int:
        """Delete a switched-off language and the platform texts written in it.

        Returns:
            How many texts went with it. Organisation texts in that language stay stored; no
            page shows them while the language is not served.

        Raises:
            DomainError: ``not_permitted``; ``invalid_configuration`` with field ``code`` for a
                language that was not added, ``enabled`` while it is still switched on, or
                ``in_use`` when it is an organisation's default language.
        """
        await self._authorize(principal)
        async with self._uow.locked() as tx:
            language = self._find(await tx.get_languages(), code)
            if language.enabled:
                raise DomainError(ErrorCode.INVALID_CONFIGURATION, "enabled")
            self._refuse_when_a_default(
                await tx.list_organisations(Scope(everything=True)), language.code
            )
            texts = await tx.delete_language(language.code)
            await record_change(
                tx,
                self._clock.now(),
                principal,
                _PERMISSION,
                None,
                None,
                f"language.remove:{language.code},texts:{texts}",
            )
        self._announce()
        return texts

    @staticmethod
    def _find(languages: list[Language], code: str) -> Language:
        """Return the added language ``code``, or raise ``invalid_configuration`` (``code``)."""
        wanted = clean_code(code)
        for language in languages:
            if language.code == wanted:
                return language
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "code")

    def _announce(self) -> None:
        """Tell this process a change was stored."""
        if self._on_change is not None:
            self._on_change()

    async def _authorize(self, principal: Principal) -> None:
        """Raise ``not_permitted`` unless the matrix grants the permission."""
        require(await self._admin.authorize(principal, _PERMISSION))

    @staticmethod
    def _refuse_when_a_default(organisations: Sequence[Organisation], code: str) -> None:
        """Refuse while an organisation's default language is ``code``.

        An organisation only names a language that is served (``default_locale`` is checked
        against the live list), so taking the language away would leave that setting on a
        language no page offers and fail the organisation's configuration export.
        """
        if any(organisation.default_locale == code for organisation in organisations):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "in_use")
