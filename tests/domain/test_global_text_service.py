"""GlobalTextService: who may change the platform's texts, what is stored and audited (ADR 0004)."""

import pytest

from app.domain import audit
from app.domain.admin import AdminService
from app.domain.errors import DomainError, ErrorCode
from app.domain.event_schema import detail_problem
from app.domain.global_text_service import GlobalTextService
from app.domain.languages import Language
from tests.fakes import clock as fake_clock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import AUDITOR, GROUP_ADMIN, ORG_ADMIN, SUPER, two_organisations
from tests.support.domain import NOW

SHIPPED = {
    "nl": {
        "home.title": "Een videogesprek plannen",
        "home.intro": "Praat met een {agent} op {date}.",
        "note.long": "Eerste regel\nTweede regel",
        "only.nl": "Alleen Nederlands",
    },
    "en": {
        "home.title": "Plan a video call",
        "home.intro": "Talk to a {agent} on {date}.",
        "note.long": "First line\nSecond line",
    },
}


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(two_organisations())


@pytest.fixture
def changed() -> list[bool]:
    return []


@pytest.fixture
def service(uow: InMemoryUnitOfWork, changed: list[bool]) -> GlobalTextService:
    clock = fake_clock.FixedClock(NOW)
    return GlobalTextService(
        uow,
        clock,
        AdminService(uow, clock),
        SHIPPED,
        on_change=lambda: changed.append(True),
    )


async def test_the_superuser_sees_every_locale_with_how_much_is_translated(
    service: GlobalTextService,
) -> None:
    summaries = await service.summaries(SUPER)

    by_locale = {s.locale: s for s in summaries}
    assert [s.locale for s in summaries] == ["nl", "en"]
    assert (by_locale["nl"].total, by_locale["nl"].translated, by_locale["nl"].overridden) == (
        4,
        4,
        0,
    )
    assert (by_locale["en"].total, by_locale["en"].translated) == (4, 3)  # only.nl is missing


async def test_a_global_text_counts_as_translated_and_overridden(
    service: GlobalTextService,
) -> None:
    await service.save(SUPER, "en", {"only.nl": "Only Dutch"})

    english = next(s for s in await service.summaries(SUPER) if s.locale == "en")

    assert (english.translated, english.overridden) == (4, 1)


@pytest.mark.parametrize("principal", [ORG_ADMIN, GROUP_ADMIN, AUDITOR])
async def test_only_the_superuser_may_open_or_change_the_global_texts(
    service: GlobalTextService, uow: InMemoryUnitOfWork, principal: object
) -> None:
    for call in (
        service.summaries(principal),  # type: ignore[arg-type]
        service.overrides(principal, "nl"),  # type: ignore[arg-type]
        service.save(principal, "nl", {"home.title": "x"}),  # type: ignore[arg-type]
        service.export(principal, "nl"),  # type: ignore[arg-type]
        service.import_texts(principal, "nl", {"home.title": "x"}),  # type: ignore[arg-type]
    ):
        with pytest.raises(DomainError) as error:
            await call
        assert error.value.code is ErrorCode.NOT_PERMITTED
    assert uow.state.global_texts == {}
    assert all(e.outcome is audit.Outcome.DENIED for e in uow.state.audit)


async def test_a_saved_text_is_stored_audited_with_keys_only_and_announced(
    service: GlobalTextService, uow: InMemoryUnitOfWork, changed: list[bool]
) -> None:
    result = await service.save(
        SUPER,
        "nl",
        {"home.title": " Plan een gesprek ", "home.intro": "Spreek een {agent} op {date}"},
    )

    assert result == ["home.title", "home.intro"]
    assert uow.state.global_texts == {
        ("nl", "home.title"): "Plan een gesprek",
        ("nl", "home.intro"): "Spreek een {agent} op {date}",
    }
    event = uow.state.audit[-1]
    assert (event.action, event.outcome, event.organisation, event.group) == (
        "texts.global.manage",
        audit.Outcome.SUCCESS,
        None,
        None,
    )
    assert event.detail == "texts.nl:home.title,home.intro"  # keys, never the text
    assert changed == [True]


async def test_none_or_the_shipped_text_brings_the_shipped_text_back(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "nl", {"home.title": "Anders", "note.long": "Een\nanders"})

    changed = await service.save(
        SUPER, "nl", {"home.title": None, "note.long": "Eerste regel\nTweede regel"}
    )

    assert changed == ["home.title", "note.long"]
    assert uow.state.global_texts == {}


async def test_unchanged_texts_are_neither_audited_nor_announced(
    service: GlobalTextService, uow: InMemoryUnitOfWork, changed: list[bool]
) -> None:
    await service.save(SUPER, "nl", {"home.title": "Anders"})
    audits, announced = len(uow.state.audit), len(changed)

    assert await service.save(SUPER, "nl", {"home.title": "Anders", "home.intro": None}) == []

    assert (len(uow.state.audit), len(changed)) == (audits, announced)


async def test_a_blank_text_brings_the_shipped_text_back(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "nl", {"home.title": "Anders"})

    assert await service.save(SUPER, "nl", {"home.title": "   "}) == ["home.title"]

    assert uow.state.global_texts == {}


@pytest.mark.parametrize(
    ("key", "text"),
    [
        ("home.intro", "Praat met een {agent}"),  # a placeholder missing
        ("home.intro", "Praat op {date} met {agent} {ssn}"),  # a placeholder too many
        ("home.title", "Plan {"),  # a malformed brace
        ("home.title", "x" * 2001),  # too long
        ("home.title", "bel\x07"),  # a control character
        ("home.title", "twee\nregels"),  # a line break where the shipped text has none
    ],
)
async def test_a_text_that_breaks_a_rule_is_refused_and_nothing_is_stored(
    service: GlobalTextService, uow: InMemoryUnitOfWork, key: str, text: str
) -> None:
    with pytest.raises(DomainError) as error:
        await service.save(SUPER, "nl", {"note.long": "Goed\nzo", key: text})

    assert (error.value.code, error.value.field) == (ErrorCode.INVALID_CONFIGURATION, key)
    assert uow.state.global_texts == {}  # saved whole or not at all


async def test_a_line_break_is_kept_where_the_shipped_text_has_one(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "nl", {"note.long": "Een\r\ntwee"})

    assert uow.state.global_texts == {("nl", "note.long"): "Een\ntwee"}


async def test_an_unknown_key_or_locale_is_refused(service: GlobalTextService) -> None:
    with pytest.raises(DomainError) as unknown_key:
        await service.save(SUPER, "nl", {"no.such.key": "x"})
    with pytest.raises(DomainError) as unknown_locale:
        await service.save(SUPER, "de", {"home.title": "x"})

    assert (unknown_key.value.code, unknown_key.value.field) == (
        ErrorCode.INVALID_CONFIGURATION,
        "no.such.key",
    )
    assert (unknown_locale.value.code, unknown_locale.value.field) == (
        ErrorCode.INVALID_CONFIGURATION,
        "locale",
    )


async def test_the_export_is_every_dutch_key_with_the_text_in_effect(
    service: GlobalTextService,
) -> None:
    await service.save(SUPER, "en", {"home.title": "Book a video call"})

    exported = await service.export(SUPER, "en")

    assert exported.source == SHIPPED["nl"]
    assert exported.current == {
        "home.title": "Book a video call",  # the global text wins
        "home.intro": "Talk to a {agent} on {date}.",
        "note.long": "First line\nSecond line",
    }  # only.nl has no English text: the translator fills it in


async def test_an_import_stores_what_differs_and_brings_back_what_equals_the_shipped_text(
    service: GlobalTextService, uow: InMemoryUnitOfWork, changed: list[bool]
) -> None:
    await service.save(SUPER, "en", {"home.title": "Old override"})
    announced = len(changed)

    result = await service.import_texts(
        SUPER,
        "en",
        {
            "home.title": "Plan a video call",  # equals the shipped text: the override goes
            "home.intro": "Speak to a {agent} on {date}.",  # new
            "only.nl": "Only Dutch",  # a text the shipped English lacks
            "note.long": "First line\nSecond line",  # as shipped: nothing to do
        },
    )

    assert (result.changed, result.removed, result.unchanged) == (2, 1, 1)
    assert uow.state.global_texts == {
        ("en", "home.intro"): "Speak to a {agent} on {date}.",
        ("en", "only.nl"): "Only Dutch",
    }
    assert uow.state.audit[-1].detail == "texts.en:import,changed:2,removed:1"
    assert len(changed) == announced + 1


async def test_an_import_is_refused_whole_for_one_bad_or_unknown_entry(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    with pytest.raises(DomainError) as bad:
        await service.import_texts(
            SUPER, "en", {"home.title": "Fine", "home.intro": "No placeholders here"}
        )
    with pytest.raises(DomainError) as unknown:
        await service.import_texts(SUPER, "en", {"home.title": "Fine", "old.key": "x"})

    assert (bad.value.code, bad.value.field) == (ErrorCode.INVALID_CONFIGURATION, "home.intro")
    assert (unknown.value.code, unknown.value.field) == (
        ErrorCode.INVALID_CONFIGURATION,
        "old.key",
    )
    assert uow.state.global_texts == {}


async def test_exporting_and_importing_again_changes_nothing(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "nl", {"home.title": "Plan een gesprek"})
    exported = await service.export(SUPER, "nl")
    audits = len(uow.state.audit)

    result = await service.import_texts(SUPER, "nl", exported.current)

    assert (result.changed, result.removed) == (0, 0)
    assert uow.state.global_texts == {("nl", "home.title"): "Plan een gesprek"}
    assert len(uow.state.audit) == audits


async def test_the_audit_detail_of_a_large_save_names_whole_keys_within_the_column(
    uow: InMemoryUnitOfWork,
) -> None:
    keys = [f"admin.section.{n}.a_rather_long_key_name" for n in range(25)]
    clock = fake_clock.FixedClock(NOW)
    service = GlobalTextService(
        uow, clock, AdminService(uow, clock), {"nl": dict.fromkeys(keys, "x")}
    )

    await service.save(SUPER, "nl", dict.fromkeys(keys, "y"))

    detail = uow.state.audit[-1].detail
    assert len(detail) <= 255
    assert detail_problem(detail) is None
    assert detail.startswith(f"texts.nl:{keys[0]},{keys[1]}")
    assert all(part.removeprefix("texts.nl:") in keys for part in detail.split(","))


async def test_an_import_entry_left_blank_never_removes_a_global_text(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    await service.save(SUPER, "nl", {"home.title": "Anders"})

    result = await service.import_texts(
        SUPER, "nl", {"home.title": "  ", "note.long": "Een\nanders"}
    )

    assert (result.changed, result.removed) == (1, 0)
    assert uow.state.global_texts == {
        ("nl", "home.title"): "Anders",
        ("nl", "note.long"): "Een\nanders",
    }


async def test_a_blank_entry_for_a_key_off_the_catalogue_is_still_refused(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    with pytest.raises(DomainError) as error:
        await service.import_texts(SUPER, "nl", {"gone.key": " ", "home.title": "Anders"})

    assert (error.value.code, error.value.field) == (ErrorCode.INVALID_CONFIGURATION, "gone.key")
    assert uow.state.global_texts == {}


async def test_a_language_added_in_the_portal_has_a_home_for_texts_before_it_is_on(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    uow.state.languages["de"] = Language("de", "Deutsch", False)

    summaries = await service.summaries(SUPER)

    assert [s.locale for s in summaries] == ["nl", "de", "en"]
    german = summaries[1]
    assert (german.total, german.translated, german.overridden) == (4, 0, 0)  # no catalogue

    await service.save(SUPER, "de", {"home.title": "Einen Videoanruf planen"})
    export = await service.export(SUPER, "de")

    assert export.current == {"home.title": "Einen Videoanruf planen"}
    assert (await service.overrides(SUPER, "de")) == {"home.title": "Einen Videoanruf planen"}
    assert (await service.summaries(SUPER))[1].translated == 1


async def test_an_added_language_takes_a_whole_po_file(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    uow.state.languages["de"] = Language("de", "Deutsch", True)

    result = await service.import_texts(
        SUPER,
        "de",
        {"home.title": "Einen Videoanruf planen", "home.intro": "Mit {agent} am {date}."},
    )

    assert (result.changed, result.removed) == (2, 0)
    assert uow.state.audit[-1].detail == "texts.de:import,changed:2,removed:0"


@pytest.mark.parametrize("operation", ["overrides", "export", "save", "import_texts"])
async def test_a_language_nobody_added_has_no_home(
    service: GlobalTextService, uow: InMemoryUnitOfWork, operation: str
) -> None:
    args = {"save": ({"home.title": "x"},), "import_texts": ({"home.title": "x"},)}.get(
        operation, ()
    )

    with pytest.raises(DomainError) as refused:
        await getattr(service, operation)(SUPER, "de", *args)

    assert (refused.value.code, refused.value.field) == (ErrorCode.INVALID_CONFIGURATION, "locale")
    assert uow.state.global_texts == {}


async def test_deleting_the_language_leaves_no_home_for_its_texts_again(
    service: GlobalTextService, uow: InMemoryUnitOfWork
) -> None:
    uow.state.languages["de"] = Language("de", "Deutsch", False)
    await service.save(SUPER, "de", {"home.title": "Titel"})
    del uow.state.languages["de"]

    with pytest.raises(DomainError):
        await service.overrides(SUPER, "de")
