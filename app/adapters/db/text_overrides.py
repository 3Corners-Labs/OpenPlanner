"""The organisation texts behind the translator: a small in-process copy of the table.

``app.i18n.Translator`` looks texts up synchronously while the database is asynchronous, so this
``OverrideSource`` keeps every organisation's texts in memory (a few dozen rows per organisation
at most: the allow-list of ``app.domain.text_overrides`` bounds it), and the agent term words of
the groups (two per locale and group at most, ADR 0077), and the platform's own texts (global
texts, the superuser's; one per key and locale, ADR 0004 §7). ``refresh`` re-reads both tables at
most every ``REFRESH_SECONDS`` (ADR 0004 §9); a process that saves a text calls
``invalidate`` so its own next request already shows the change, and the other process (web or
worker) converges within the interval.
"""

import time
from collections.abc import Callable, Mapping

import structlog

from app.domain.ports import UnitOfWork
from app.domain.tenant_context import platform_work

log = structlog.get_logger()

REFRESH_SECONDS = 5.0
"""How long a process may show a stale text (ADR 0004 §9, fixed: a cache bound, not a policy)."""


class CachedTextOverrides:
    """``OverrideSource`` over the text tables, cached per process.

    Args:
        uow: Opens the read transaction that loads the table; may be given later with
            ``attach`` (the web app builds its translator before the database is open).
        monotonic: Seconds on a clock that never goes back; replaced in tests.
    """

    def __init__(
        self, uow: UnitOfWork | None = None, monotonic: Callable[[], float] = time.monotonic
    ) -> None:
        """Start empty; the first ``refresh`` loads the table."""
        self._uow = uow
        self._monotonic = monotonic
        self._texts: dict[tuple[int, str, str], str] = {}
        self._group_terms: dict[tuple[int, str, str], str] = {}
        self._global: dict[tuple[str, str], str] = {}
        self._languages: dict[str, str] = {}
        self._loaded_at: float | None = None
        self._invalidations = 0

    def get(
        self, locale: str, key: str, organisation_id: int | None, group_id: int | None = None
    ) -> str | None:
        """Return the text of ``key`` in ``locale`` for the group or the organisation, or ``None``.

        A ``group_id`` asks for the group's own word of the agent term (ADR 0077);
        ``organisation_id=None`` asks for the platform's own text (ADR 0004 §4).
        """
        if group_id is not None:
            return self._group_terms.get((group_id, locale, key))
        if organisation_id is None:
            return self._global.get((locale, key))
        return self._texts.get((organisation_id, locale, key))

    def languages(self) -> Mapping[str, str]:
        """Return the enabled languages added in the portal: code to the language's own name."""
        return self._languages

    def attach(self, uow: UnitOfWork) -> None:
        """Give the source its database; the next ``refresh`` loads the table."""
        self._uow = uow
        self.invalidate()

    def invalidate(self) -> None:
        """Make the next ``refresh`` read the table, whatever its age.

        Also when a refresh is reading right now: that read may have started before the change.
        """
        self._loaded_at = None
        self._invalidations += 1

    async def refresh(self) -> None:
        """Re-read the table unless it was read less than ``REFRESH_SECONDS`` ago.

        A failed read keeps the last copy (the shipped texts at first) and is retried after the
        same interval, so pages keep rendering while the database is unwell.
        """
        if self._uow is None:
            return
        now = self._monotonic()
        if self._loaded_at is not None and now - self._loaded_at < REFRESH_SECONDS:
            return
        seen = self._invalidations
        try:
            # Platform work (ADR 0138 point 6): one copy for the process, every organisation's
            # texts in it; a page reads only its own organisation's from the copy.
            with platform_work():
                async with self._uow.read() as tx:
                    texts = await tx.get_all_organisation_texts()
                    group_terms = await tx.get_all_group_terms()
                    global_texts, languages = self._global, self._languages
                    try:  # the newest tables (migrations 0128, 0129): each keeps its own last copy
                        global_texts = await tx.get_global_texts()  # when its read fails, and a
                    except (
                        Exception
                    ) as exc:  # failure never stops the other texts (e.g. not migrated)
                        log.warning("i18n.global_texts_refresh_failed", error=type(exc).__name__)
                    try:
                        languages = {
                            language.code: language.autonym
                            for language in await tx.get_languages()
                            if language.enabled
                        }
                    except Exception as exc:
                        log.warning("i18n.languages_refresh_failed", error=type(exc).__name__)
            # Each table is replaced whole or kept, and only when no save announced itself while
            # the tables were read: those rows may be older than the save, and a newer read must
            # not be replaced.
            if seen == self._invalidations:
                self._texts, self._group_terms, self._global = texts, group_terms, global_texts
                self._languages = languages
        except Exception as exc:  # a missing table or a busy database must not fail a page
            log.warning("i18n.overrides_refresh_failed", error=type(exc).__name__)
        if seen == self._invalidations:
            self._loaded_at = now
