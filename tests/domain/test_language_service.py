"""LanguageService: who may add, switch and delete a language, and what is audited (ADR 0004)."""

import pytest

from app.domain import audit
from app.domain.admin import AdminService
from app.domain.errors import DomainError, ErrorCode
from app.domain.event_schema import detail_problem
from app.domain.language_service import LanguageService
from app.domain.languages import Language
from app.domain.scheduling import Organisation
from tests.fakes import clock as fake_clock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import AUDITOR, GROUP_ADMIN, ORG_ADMIN, SUPER, two_organisations
from tests.support.domain import NOW

KNOWN = {
    "nl": "Nederlands",
    "en": "English",
    "de": "Deutsch",
    "fr": "Français",
    "pt-br": "Português (Brasil)",
    "es": "Español",
}


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(two_organisations())


@pytest.fixture
def changed() -> list[bool]:
    return []


def _service(uow: InMemoryUnitOfWork, changed: list[bool], limit: int = 3) -> LanguageService:
    clock = fake_clock.FixedClock(NOW)
    return LanguageService(
        uow,
        clock,
        AdminService(uow, clock),
        ("nl", "en"),
        KNOWN.get,
        lambda: limit,
        on_change=lambda: changed.append(True),
    )


@pytest.fixture
def service(uow: InMemoryUnitOfWork, changed: list[bool]) -> LanguageService:
    return _service(uow, changed)


async def _refused(call: object) -> DomainError:
    with pytest.raises(DomainError) as refused:
        await call  # type: ignore[misc]
    return refused.value


async def test_a_new_language_takes_its_own_name_and_starts_switched_off(
    service: LanguageService, changed: list[bool]
) -> None:
    language = await service.add(SUPER, "DE", "")

    assert language == Language("de", "Deutsch", False)
    assert await service.languages(SUPER) == [language]
    assert changed == [True]


async def test_the_superuser_may_choose_the_name_shown_in_the_language_choice(
    service: LanguageService,
) -> None:
    language = await service.add(SUPER, "pt_BR", " Português do Brasil ")

    assert language == Language("pt-br", "Português do Brasil", False)


@pytest.mark.parametrize("who", [ORG_ADMIN, GROUP_ADMIN, AUDITOR])
async def test_only_the_superuser_may_use_it(service: LanguageService, who: object) -> None:
    for call in (
        service.languages(who),  # type: ignore[arg-type]
        service.add(who, "de", ""),  # type: ignore[arg-type]
        service.set_enabled(who, "de", True),  # type: ignore[arg-type]
        service.remove(who, "de"),  # type: ignore[arg-type]
    ):
        assert (await _refused(call)).code is ErrorCode.NOT_PERMITTED


@pytest.mark.parametrize("code", ["", "deutsch", "../x", "xx", "zz-zz"])
async def test_a_code_nobody_knows_is_refused_and_stores_nothing(
    service: LanguageService, code: str, uow: InMemoryUnitOfWork
) -> None:
    error = await _refused(service.add(SUPER, code, "Name"))

    assert (error.code, error.field) == (ErrorCode.INVALID_CONFIGURATION, "code")
    assert uow.state.languages == {}


@pytest.mark.parametrize("code", ["nl", "en"])
async def test_a_shipped_language_is_already_there(service: LanguageService, code: str) -> None:
    error = await _refused(service.add(SUPER, code, ""))

    assert error.field == "taken"


async def test_a_language_cannot_be_added_twice(service: LanguageService) -> None:
    await service.add(SUPER, "de", "")

    assert (await _refused(service.add(SUPER, "de", "Nochmal"))).field == "taken"


async def test_a_bad_name_is_refused(service: LanguageService) -> None:
    assert (await _refused(service.add(SUPER, "de", "{Deutsch}"))).field == "autonym"


async def test_no_more_languages_than_the_limit(
    uow: InMemoryUnitOfWork, changed: list[bool]
) -> None:
    service = _service(uow, changed, limit=2)
    await service.add(SUPER, "de", "")
    await service.add(SUPER, "fr", "")

    assert (await _refused(service.add(SUPER, "es", ""))).field == "limit"
    assert sorted(uow.state.languages) == ["de", "fr"]


async def test_switching_on_and_off_is_stored_audited_and_announced(
    service: LanguageService, uow: InMemoryUnitOfWork, changed: list[bool]
) -> None:
    await service.add(SUPER, "de", "")
    changed.clear()

    await service.set_enabled(SUPER, "de", True)
    assert uow.state.languages["de"].enabled
    await service.set_enabled(SUPER, "DE", False)
    assert not uow.state.languages["de"].enabled

    details = [e.detail for e in uow.state.audit if e.detail.startswith("language")]
    assert details == ["language.add:de", "language.enable:de", "language.disable:de"]
    assert changed == [True, True]


async def test_switching_to_the_state_it_is_in_changes_and_audits_nothing(
    service: LanguageService, uow: InMemoryUnitOfWork, changed: list[bool]
) -> None:
    await service.add(SUPER, "de", "")
    changed.clear()
    before = len(uow.state.audit)

    await service.set_enabled(SUPER, "de", False)

    assert len(uow.state.audit) == before
    assert changed == []


@pytest.mark.parametrize("code", ["nl", "en", "fr", "nonsense"])
async def test_only_an_added_language_can_be_switched(service: LanguageService, code: str) -> None:
    error = await _refused(service.set_enabled(SUPER, code, True))

    assert (error.code, error.field) == (ErrorCode.INVALID_CONFIGURATION, "code")


async def test_a_language_that_is_on_cannot_be_deleted(
    service: LanguageService, uow: InMemoryUnitOfWork
) -> None:
    await service.add(SUPER, "de", "")
    await service.set_enabled(SUPER, "de", True)

    assert (await _refused(service.remove(SUPER, "de"))).field == "enabled"
    assert "de" in uow.state.languages


async def test_a_language_an_organisation_uses_as_its_default_stays_on(
    service: LanguageService, uow: InMemoryUnitOfWork
) -> None:
    await service.add(SUPER, "de", "")
    await service.set_enabled(SUPER, "de", True)
    uow.state.organisations[1] = Organisation(1, "Demo", "demo", default_locale="de")

    assert (await _refused(service.set_enabled(SUPER, "de", False))).field == "in_use"
    assert uow.state.languages["de"].enabled
    uow.state.languages["de"] = Language("de", "Deutsch", False)  # off by other means
    assert (await _refused(service.remove(SUPER, "de"))).field == "in_use"
    assert "de" in uow.state.languages

    uow.state.organisations[1] = Organisation(1, "Demo", "demo", default_locale="nl")
    await service.remove(SUPER, "de")
    assert "de" not in uow.state.languages


async def test_deleting_a_language_takes_its_texts_along_and_no_others(
    service: LanguageService, uow: InMemoryUnitOfWork, changed: list[bool]
) -> None:
    await service.add(SUPER, "de", "")
    uow.state.global_texts.update(
        {("de", "a"): "x", ("de", "b"): "y", ("en", "a"): "kept", ("nl", "a"): "kept"}
    )
    changed.clear()

    count = await service.remove(SUPER, "de")

    assert count == 2
    assert uow.state.languages == {}
    assert uow.state.global_texts == {("en", "a"): "kept", ("nl", "a"): "kept"}
    assert changed == [True]
    assert uow.state.audit[-1].detail == "language.remove:de,texts:2"


async def test_the_audit_details_name_the_code_never_a_name_or_a_text(
    service: LanguageService, uow: InMemoryUnitOfWork
) -> None:
    await service.add(SUPER, "de", "Deutsch")
    await service.set_enabled(SUPER, "de", True)

    events = [e for e in uow.state.audit if e.detail.startswith("language")]
    assert len(events) == 2
    assert all(e.outcome is audit.Outcome.SUCCESS for e in events)
    assert all("Deutsch" not in e.detail for e in events)
    assert all(detail_problem(e.detail) is None for e in events)
