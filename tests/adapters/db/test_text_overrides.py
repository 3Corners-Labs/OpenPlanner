"""The cached organisation-text source behind the translator (ADR 0004 §9, ADR 0074)."""

import pytest

from app.adapters.db.text_overrides import REFRESH_SECONDS, CachedTextOverrides
from app.domain.languages import Language
from app.i18n import Translator
from tests.fakes.persistence import InMemoryTransaction, InMemoryUnitOfWork
from tests.support.admin import two_organisations


class Ticker:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _source(uow: InMemoryUnitOfWork, ticker: Ticker) -> CachedTextOverrides:
    return CachedTextOverrides(uow, ticker)


async def test_nothing_is_known_before_the_first_refresh_and_no_global_text_is_set() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Eigen"}
    source = _source(uow, Ticker())

    assert source.get("nl", "booked.text", 1) is None

    await source.refresh()

    assert source.get("nl", "booked.text", 1) == "Eigen"
    assert source.get("nl", "booked.text", 2) is None  # another organisation
    assert source.get("en", "booked.text", 1) is None  # another locale
    assert source.get("nl", "booked.text", None) is None  # no global text stored


async def test_refresh_reads_the_database_at_most_every_interval() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    ticker = Ticker()
    source = _source(uow, ticker)
    await source.refresh()
    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Nieuw"}

    ticker.now += REFRESH_SECONDS - 0.1
    await source.refresh()
    assert source.get("nl", "booked.text", 1) is None

    ticker.now += 0.2
    await source.refresh()
    assert source.get("nl", "booked.text", 1) == "Nieuw"


async def test_invalidate_makes_the_next_refresh_read_at_once() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    source = _source(uow, Ticker())
    await source.refresh()
    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Nieuw"}

    source.invalidate()
    await source.refresh()

    assert source.get("nl", "booked.text", 1) == "Nieuw"


async def test_a_removed_text_disappears_after_a_refresh() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Eigen"}
    source = _source(uow, Ticker())
    await source.refresh()
    uow.state.organisation_texts[1] = {}

    source.invalidate()
    await source.refresh()

    assert source.get("nl", "booked.text", 1) is None


async def test_the_translator_prefers_the_organisation_text_over_the_catalogue() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.organisation_texts[1] = {("nl", "greeting"): "Welkom {name}"}
    source = _source(uow, Ticker())
    translator = Translator({"nl": {"greeting": "Hallo {name}"}}, source)

    await translator.refresh()

    assert translator.gettext("nl", "greeting", organisation_id=1, name="Ada") == "Welkom Ada"
    assert translator.gettext("nl", "greeting", organisation_id=2, name="Ada") == "Hallo Ada"
    assert translator.gettext("nl", "greeting", name="Ada") == "Hallo Ada"


async def test_without_a_database_the_shipped_texts_apply() -> None:
    source = CachedTextOverrides()

    await source.refresh()

    assert source.get("nl", "booked.text", 1) is None


async def test_attaching_the_database_loads_it_on_the_next_refresh() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Eigen"}
    source = CachedTextOverrides()

    source.attach(uow)
    await source.refresh()

    assert source.get("nl", "booked.text", 1) == "Eigen"


class BrokenUnitOfWork(InMemoryUnitOfWork):
    """A database whose texts cannot be read (for example a table that is not migrated yet)."""

    def read(self):  # type: ignore[no-untyped-def]
        raise RuntimeError("no such table")


async def test_a_failed_read_keeps_the_last_copy_and_retries_after_the_interval() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Eigen"}
    ticker = Ticker()
    source = CachedTextOverrides(uow, ticker)
    await source.refresh()

    source.attach(BrokenUnitOfWork(two_organisations()))
    await source.refresh()  # does not raise
    assert source.get("nl", "booked.text", 1) == "Eigen"

    source.attach(uow)
    ticker.now += REFRESH_SECONDS
    await source.refresh()
    assert source.get("nl", "booked.text", 1) == "Eigen"


async def test_a_database_that_cannot_be_read_leaves_the_shipped_texts() -> None:
    source = CachedTextOverrides(BrokenUnitOfWork(two_organisations()))

    await source.refresh()

    assert source.get("nl", "booked.text", 1) is None


async def test_a_global_text_is_asked_with_no_organisation_and_loads_with_the_rest() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.global_texts = {("nl", "booked.text"): "Globaal", ("de", "booked.text"): "Global"}
    source = _source(uow, Ticker())

    assert source.get("nl", "booked.text", None) is None

    await source.refresh()

    assert source.get("nl", "booked.text", None) == "Globaal"
    assert source.get("de", "booked.text", None) == "Global"
    assert source.get("en", "booked.text", None) is None


async def test_a_global_text_beats_the_catalogue_and_an_organisation_text_beats_both() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.global_texts = {("nl", "greeting"): "Goedendag {name}"}
    uow.state.organisation_texts[1] = {("nl", "greeting"): "Welkom {name}"}
    translator = Translator(
        {"nl": {"greeting": "Hallo {name}", "bye": "Dag"}}, _source(uow, Ticker())
    )

    await translator.refresh()

    assert translator.gettext("nl", "greeting", organisation_id=1, name="Ada") == "Welkom Ada"
    assert translator.gettext("nl", "greeting", organisation_id=2, name="Ada") == "Goedendag Ada"
    assert translator.gettext("nl", "greeting", name="Ada") == "Goedendag Ada"
    assert translator.gettext("nl", "bye") == "Dag"  # no text of its own anywhere


async def test_a_global_text_does_not_hide_a_group_term() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.global_texts = {("nl", "term.agent"): "medewerker"}
    source = _source(uow, Ticker())

    await source.refresh()

    assert source.get("nl", "term.agent", None, group_id=1) is None  # only the group's own word


async def test_a_platform_text_table_that_cannot_be_read_keeps_only_its_own_last_copy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Eigen"}
    uow.state.global_texts = {("nl", "greeting"): "Oud"}
    ticker = Ticker()
    source = _source(uow, ticker)
    await source.refresh()

    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Nieuw"}
    uow.state.global_texts = {("nl", "greeting"): "Nieuw globaal"}
    uow.state.languages = {"de": Language("de", "Deutsch", True)}

    async def broken(self: object) -> dict[tuple[str, str], str]:
        raise RuntimeError("no such table")

    monkeypatch.setattr(InMemoryTransaction, "get_global_texts", broken)
    ticker.now += REFRESH_SECONDS
    await source.refresh()  # does not raise

    assert source.get("nl", "booked.text", 1) == "Nieuw"  # the organisation layer still loads
    assert source.get("nl", "greeting", None) == "Oud"  # the platform layer keeps its last copy
    assert dict(source.languages()) == {"de": "Deutsch"}  # the language list still loads


async def test_a_save_announced_while_a_refresh_reads_is_read_again_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.global_texts = {("nl", "greeting"): "Oud"}
    source = _source(uow, Ticker())
    original = InMemoryTransaction.get_global_texts

    async def saved_meanwhile(self: InMemoryTransaction) -> dict[tuple[str, str], str]:
        texts = await original(self)
        source.invalidate()  # a save in this process announces itself during the read
        return texts

    monkeypatch.setattr(InMemoryTransaction, "get_global_texts", saved_meanwhile)
    await source.refresh()
    monkeypatch.setattr(InMemoryTransaction, "get_global_texts", original)
    uow.state.global_texts = {("nl", "greeting"): "Nieuw"}

    await source.refresh()  # no time has passed, yet the announced change is read

    assert source.get("nl", "greeting", None) == "Nieuw"


async def test_a_slower_refresh_never_replaces_what_a_newer_one_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.global_texts = {("nl", "greeting"): "Oud"}
    source = _source(uow, Ticker())
    original = InMemoryTransaction.get_global_texts
    reads: list[int] = []

    async def slow_first_read(self: InMemoryTransaction) -> dict[tuple[str, str], str]:
        reads.append(1)
        mine = len(reads)
        stale = dict(await original(self))
        if mine == 1:
            uow.state.global_texts = {("nl", "greeting"): "Nieuw"}  # a save commits meanwhile
            source.invalidate()
            await source.refresh()  # a newer refresh runs to the end while this one waits
        return stale if mine == 1 else await original(self)

    monkeypatch.setattr(InMemoryTransaction, "get_global_texts", slow_first_read)
    await source.refresh()

    assert source.get("nl", "greeting", None) == "Nieuw"


async def test_only_enabled_languages_are_served_and_a_switch_shows_after_the_interval() -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.languages = {
        "de": Language("de", "Deutsch", True),
        "fr": Language("fr", "Français", False),
    }
    ticker = Ticker()
    source = _source(uow, ticker)
    await source.refresh()

    assert dict(source.languages()) == {"de": "Deutsch"}

    uow.state.languages["fr"] = Language("fr", "Français", True)
    source.invalidate()
    await source.refresh()

    assert dict(source.languages()) == {"de": "Deutsch", "fr": "Français"}


async def test_languages_that_cannot_be_read_keep_their_last_copy_and_the_other_texts_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    uow = InMemoryUnitOfWork(two_organisations())
    uow.state.languages = {"de": Language("de", "Deutsch", True)}
    ticker = Ticker()
    source = _source(uow, ticker)
    await source.refresh()
    uow.state.organisation_texts[1] = {("nl", "booked.text"): "Nieuw"}
    uow.state.global_texts = {("nl", "greeting"): "Nieuw globaal"}

    async def broken(self: object) -> list[Language]:
        raise RuntimeError("no such table")

    monkeypatch.setattr(InMemoryTransaction, "get_languages", broken)
    ticker.now += REFRESH_SECONDS
    await source.refresh()  # does not raise

    assert source.get("nl", "booked.text", 1) == "Nieuw"
    assert source.get("nl", "greeting", None) == "Nieuw globaal"  # its own table still loads
    assert dict(source.languages()) == {"de": "Deutsch"}
