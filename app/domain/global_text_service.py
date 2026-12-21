"""Global texts: the platform's own wording of every text, in every language (ADR 0004 §4, §7).

The superuser (``texts.global.manage``) replaces the shipped text of any catalogue key in one
locale, for every organisation that has no wording of its own for it (organisation texts, ADR
0074, come first in the lookup chain). A whole language can be written outside the code: the
superuser downloads a ``.po`` file for a translator and uploads the translated file. A language
the superuser added (``LanguageService``, step 4b) has no catalogue, only these texts. Every
change asks ``AdminService.authorize`` first, is validated whole-or-nothing and is audited in
the same transaction with the keys, never the texts.

    view    texts.global.manage   the locales with their completeness, a locale's own texts
    save    texts.global.manage   store or, with ``None``, remove texts of one locale
    export  texts.global.manage   the Dutch source and the text in effect, for a ``.po`` file
    import  texts.global.manage   store the entries of an uploaded ``.po`` file

The shipped Dutch catalogue is the source: a text of any locale must use exactly the placeholders
of the Dutch text of the same key (the shipped catalogues are held to the same rule by
``tests/i18n/test_catalogues.py``), so the templates keep receiving the values they ask for.
"""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

from app.domain.admin import AdminService, record_change, require
from app.domain.authorization import Permission, Principal
from app.domain.errors import DomainError, ErrorCode
from app.domain.languages import Language
from app.domain.message_texts import MAX_BODY_LENGTH, check_text, used_placeholders
from app.domain.ports import Clock, UnitOfWork

_PERMISSION = Permission.TEXTS_GLOBAL_MANAGE
SOURCE_LOCALE = "nl"
"""The shipped catalogue every other one is held to: the default locale (ADR 0004 §4)."""

_DETAIL_LENGTH = 255
"""The width of the audit event's detail column."""


@dataclass(frozen=True)
class LocaleSummary:
    """How complete one locale is, for the overview.

    Attributes:
        locale: The locale code.
        total: The keys of the Dutch catalogue.
        translated: Keys with a text in this locale, shipped or global.
        overridden: Keys with a global text in this locale.
    """

    locale: str
    total: int
    translated: int
    overridden: int


@dataclass(frozen=True)
class TextExport:
    """What a translator's ``.po`` file is made of.

    Attributes:
        source: Every key of the Dutch catalogue with its text.
        current: The text in effect per key in the locale; keys without a text are absent.
    """

    source: Mapping[str, str]
    current: Mapping[str, str]


@dataclass(frozen=True)
class ImportResult:
    """What an import did.

    Attributes:
        changed: Entries stored as a global text (new or different).
        removed: Global texts removed because the entry equals the shipped text.
        unchanged: Entries that needed no change.
    """

    changed: int
    removed: int
    unchanged: int


class GlobalTextService:
    """Application service for the platform's global texts.

    Args:
        uow: Opens database transactions.
        clock: Current time, for audit events.
        admin: Authorises changes and audits refusals.
        shipped: The shipped catalogue per locale; Dutch is the source of every key.
        on_change: Called after texts were stored, so this process shows them at once.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        shipped: Mapping[str, Mapping[str, str]],
        *,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._shipped = shipped
        self._on_change = on_change

    async def summaries(self, principal: Principal) -> list[LocaleSummary]:
        """Return every locale with its completeness, Dutch first.

        Raises:
            DomainError: ``not_permitted``.
        """
        await self._authorize(principal)
        async with self._uow.read() as tx:
            stored = await tx.get_global_texts()
            added = await tx.get_languages()
        source = self._shipped[SOURCE_LOCALE]
        result: list[LocaleSummary] = []
        for locale in self._locales(added):
            effective = self._effective(locale, stored)
            result.append(
                LocaleSummary(
                    locale,
                    len(source),
                    sum(1 for key in source if key in effective),
                    sum(1 for stored_locale, _ in stored if stored_locale == locale),
                )
            )
        return result

    async def overrides(self, principal: Principal, locale: str) -> dict[str, str]:
        """Return the global texts of ``locale`` by key.

        Raises:
            DomainError: ``not_permitted``; ``invalid_configuration`` for an unknown locale.
        """
        await self._authorize(principal)
        async with self._uow.read() as tx:
            self._check_locale(locale, await tx.get_languages())
            stored = await tx.get_global_texts()
        return {
            key: text for (stored_locale, key), text in stored.items() if stored_locale == locale
        }

    async def export(self, principal: Principal, locale: str) -> TextExport:
        """Return the Dutch source and the text in effect of ``locale``, for a ``.po`` file.

        Raises:
            DomainError: ``not_permitted``; ``invalid_configuration`` for an unknown locale.
        """
        await self._authorize(principal)
        async with self._uow.read() as tx:
            self._check_locale(locale, await tx.get_languages())
            stored = await tx.get_global_texts()
        return TextExport(self._shipped[SOURCE_LOCALE], self._effective(locale, stored))

    async def save(
        self, principal: Principal, locale: str, texts: Mapping[str, str | None]
    ) -> list[str]:
        """Store the global texts of one locale; ``None`` brings a key's shipped text back.

        A text equal to the shipped one is the same as ``None``. Every text is validated before
        anything is stored, so a form is saved whole or not at all. Returns the keys that
        changed, in the order given.

        Raises:
            DomainError: ``not_permitted``; ``invalid_configuration`` with field ``locale``,
                the key of the first text that is invalid or not in the catalogue.
        """
        await self._authorize(principal)
        wanted = self._clean_all(locale, texts)
        stored, removed = await self._apply(principal, locale, wanted, _save_detail)
        return [key for key in wanted if key in stored or key in removed]

    async def import_texts(
        self, principal: Principal, locale: str, entries: Mapping[str, str]
    ) -> ImportResult:
        """Store the translated entries of an uploaded ``.po`` file as global texts.

        An entry equal to the shipped text removes the global text of its key; keys the file
        leaves out stay as they are. A file that is not entirely valid changes nothing.

        Raises:
            DomainError: ``not_permitted``; ``invalid_configuration`` with field ``locale``
                or the key of the first text that is invalid or not in the catalogue.
        """
        await self._authorize(principal)
        self._check_keys(entries)
        # A file leaves a key it has no text for blank; that never removes a global text.
        translated = {key: text for key, text in entries.items() if text.strip()}
        wanted = self._clean_all(locale, translated)
        stored, removed = await self._apply(principal, locale, wanted, _import_detail)
        return ImportResult(len(stored), len(removed), len(wanted) - len(stored) - len(removed))

    async def _apply(
        self,
        principal: Principal,
        locale: str,
        wanted: Mapping[str, str | None],
        detail: Callable[[str, list[str], list[str]], str],
    ) -> tuple[list[str], list[str]]:
        """Write what differs from the store, audit it and announce it; return what was done.

        Returns:
            The keys stored with a text and the keys whose global text was removed, in the order
            of ``wanted``. Nothing is written or audited when nothing differs.
        """
        stored: list[str] = []
        removed: list[str] = []
        async with self._uow.locked() as tx:
            self._check_locale(locale, await tx.get_languages())
            current = await tx.get_global_texts()
            for key, text in wanted.items():
                if current.get((locale, key)) == text:
                    continue
                await tx.save_global_text(locale, key, text)
                (removed if text is None else stored).append(key)
            if stored or removed:
                await record_change(
                    tx,
                    self._clock.now(),
                    principal,
                    _PERMISSION,
                    None,
                    None,
                    detail(locale, stored, removed),
                )
        if (stored or removed) and self._on_change is not None:
            self._on_change()
        return stored, removed

    def _check_keys(self, keys: Iterable[str]) -> None:
        """Raise ``invalid_configuration`` (field: the key) for a key off the Dutch catalogue."""
        source = self._shipped[SOURCE_LOCALE]
        for key in keys:
            if key not in source:
                raise DomainError(ErrorCode.INVALID_CONFIGURATION, key)

    def _clean_all(self, locale: str, texts: Mapping[str, str | None]) -> dict[str, str | None]:
        """Return the texts to store per key, ``None`` where the shipped text applies.

        Raises:
            DomainError: ``invalid_configuration`` for a key off the catalogue or a bad text.
        """
        source = self._shipped[SOURCE_LOCALE]
        shipped = self._shipped.get(locale, {})
        wanted: dict[str, str | None] = {}
        for key, text in texts.items():
            if key not in source:
                raise DomainError(ErrorCode.INVALID_CONFIGURATION, key)
            cleaned = (
                None
                if text is None or not text.strip()
                else clean_global_text(key, text, source[key])
            )
            wanted[key] = None if cleaned is None or cleaned == shipped.get(key) else cleaned
        return wanted

    def _effective(self, locale: str, stored: Mapping[tuple[str, str], str]) -> dict[str, str]:
        """Return the text in effect per key of ``locale``: the global text, else the shipped."""
        effective = dict(self._shipped.get(locale, {}))
        effective.update({key: t for (loc, key), t in stored.items() if loc == locale})
        return effective

    def _locales(self, added: Iterable[Language]) -> list[str]:
        """Return the locales texts can be written in, Dutch first: shipped and added ones.

        A language that was added but is switched off is on the list: its texts are written
        before it is switched on (ADR 0004 §7).
        """
        codes = {*self._shipped, *(language.code for language in added)} - {SOURCE_LOCALE}
        return [SOURCE_LOCALE, *sorted(codes)]

    def _check_locale(self, locale: str, added: Iterable[Language]) -> None:
        """Raise ``invalid_configuration`` (field ``locale``) for a locale without a home."""
        if locale not in self._locales(added):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "locale")

    async def _authorize(self, principal: Principal) -> None:
        """Raise ``not_permitted`` unless the matrix grants the permission."""
        require(await self._admin.authorize(principal, _PERMISSION))


def _save_detail(locale: str, stored: list[str], removed: list[str]) -> str:
    """Return the audit detail of a save: the locale and as many key names as fit the column.

    Whole names only, so a cut never leaves half a key or an empty part (the detail convention
    of ``event_schema.detail_problem``); the first key is always there.
    """
    keys = [*stored, *removed]
    detail = f"texts.{locale}:{keys[0]}"
    for key in keys[1:]:
        if len(detail) + 1 + len(key) > _DETAIL_LENGTH:
            break
        detail += f",{key}"
    return detail[:_DETAIL_LENGTH]


def _import_detail(locale: str, stored: list[str], removed: list[str]) -> str:
    """Return the audit detail of an import: the locale and the counts, never a text."""
    return f"texts.{locale}:import,changed:{len(stored)},removed:{len(removed)}"


def clean_global_text(key: str, text: str, source: str) -> str:
    """Return the trimmed ``text`` of ``key`` if it may replace the Dutch ``source``.

    The rules of every text (``check_text``, ADR 0004 §8) with the placeholders of ``source``,
    one line unless the source has a line break, and one more: exactly the placeholders of the
    source, so a template keeps receiving the values it asks for.

    Raises:
        DomainError: ``invalid_configuration`` with the key as field.
    """
    names = used_placeholders(source) or frozenset()
    cleaned = check_text(key, text, names, MAX_BODY_LENGTH, single_line="\n" not in source)
    if used_placeholders(cleaned) != names:
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, key)
    return cleaned
