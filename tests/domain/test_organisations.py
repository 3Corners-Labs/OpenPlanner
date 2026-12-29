"""OrganisationService: the superuser creates and edits (audited); reading follows the scope."""

from dataclasses import replace

import pytest

from app.domain.admin import AdminService
from app.domain.alert_model import AlertChannelKind, AlertTarget
from app.domain.api_clients import ApiClient
from app.domain.audit import Outcome
from app.domain.authorization import Role
from app.domain.branding import Branding
from app.domain.errors import DomainError, ErrorCode
from app.domain.organisations import NewOrganisation, OrganisationService, OrganisationSettings
from app.domain.scheduling import Organisation
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW, make_group
from tests.support.principals import principal

SUPER = principal("s-1", "S", frozenset({Role.SUPERUSER}), frozenset(), frozenset())
ORG_ADMIN = principal("o-1", "O", frozenset({Role.ORG_ADMIN}), frozenset({"demo"}), frozenset())
OTHER_ADMIN = principal("o-2", "P", frozenset({Role.ORG_ADMIN}), frozenset({"andere"}), frozenset())
AUDITOR = principal("a-1", "A", frozenset({Role.AUDITOR}), frozenset({"demo"}), frozenset())
GROUP_ADMIN = principal("g-1", "G", frozenset({Role.GROUP_ADMIN}), frozenset(), frozenset({"demo"}))
LOCALES = ("nl", "en")


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = State(next_id=2)
    state.organisation_slugs = {1: "demo"}
    state.organisations = {1: Organisation(1, "Demo-acme", "demo")}
    return InMemoryUnitOfWork(state)


@pytest.fixture
def service(uow: InMemoryUnitOfWork) -> OrganisationService:
    clock = FixedClock(NOW)
    return OrganisationService(uow, clock, AdminService(uow, clock), LOCALES)


async def test_superuser_creates_an_organisation_and_it_is_audited(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    created = await service.create(SUPER, NewOrganisation("Acme Noord", "noord", "en"))

    assert (created.name, created.slug, created.default_locale) == ("Acme Noord", "noord", "en")
    assert await service.get(SUPER, "noord") == created
    assert [o.slug for o in await service.organisations(SUPER)] == ["demo", "noord"]
    event = uow.state.audit[-1]
    assert (event.action, event.outcome, event.organisation, event.detail) == (
        "organisation.manage",
        Outcome.SUCCESS,
        "noord",
        "create",
    )


@pytest.mark.parametrize(
    ("name", "slug", "locale", "field"),
    [
        ("", "noord", "nl", "name"),
        ("x" * 201, "noord", "nl", "name"),
        ("Noord\n", "noord", "nl", "name"),
        ("Noord", "Noord", "nl", "slug"),
        ("Noord", "noord-", "nl", "slug"),
        ("Noord", "a" * 65, "nl", "slug"),
        ("Noord", "noord", "de", "default_locale"),
    ],
)
async def test_invalid_input_is_refused_with_its_field(
    service: OrganisationService, name: str, slug: str, locale: str, field: str
) -> None:
    with pytest.raises(DomainError) as error:
        await service.create(SUPER, NewOrganisation(name, slug, locale))
    assert (error.value.code, error.value.field) == (ErrorCode.INVALID_CONFIGURATION, field)


@pytest.mark.parametrize("slug", ["demo", "new"])
async def test_a_taken_or_reserved_slug_is_refused(
    service: OrganisationService, uow: InMemoryUnitOfWork, slug: str
) -> None:
    with pytest.raises(DomainError) as error:
        await service.create(SUPER, NewOrganisation("Dubbel", slug, "nl"))
    assert (error.value.code, error.value.field) == (ErrorCode.SLUG_TAKEN, "slug")
    assert len(uow.state.organisations) == 1


async def test_org_admin_may_not_create_or_edit_organisations(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    with pytest.raises(DomainError) as created:
        await service.create(ORG_ADMIN, NewOrganisation("Noord", "noord", "nl"))
    with pytest.raises(DomainError) as updated:
        await service.update(ORG_ADMIN, "demo", OrganisationSettings("Eigen naam", "nl"))
    with pytest.raises(DomainError) as edit_form:
        await service.get(ORG_ADMIN, "demo")

    for error in (created, updated, edit_form):
        assert error.value.code is ErrorCode.NOT_PERMITTED
    assert uow.state.organisations[1].name == "Demo-acme"
    assert [e.outcome for e in uow.state.audit] == [Outcome.DENIED] * 3


def _add_other_organisation(uow: InMemoryUnitOfWork) -> None:
    """Add a second organisation, so a scope has something to leave out."""
    uow.state.organisation_slugs[2] = "andere"
    uow.state.organisations[2] = Organisation(2, "Andere acme", "andere")


async def test_reading_follows_the_scope_of_organisation_view(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    _add_other_organisation(uow)
    everything = await service.organisations(SUPER)
    own = await service.organisations(ORG_ADMIN)
    other = await service.organisations(OTHER_ADMIN)
    auditor = await service.organisations(AUDITOR)

    assert [o.slug for o in everything] == ["andere", "demo"]
    assert [o.slug for o in own] == ["demo"]
    assert [o.slug for o in other] == ["andere"]
    assert [o.slug for o in auditor] == ["demo"]
    assert (await service.view(ORG_ADMIN, "demo")).name == "Demo-acme"
    assert (await service.view(AUDITOR, "demo")).slug == "demo"


async def test_an_organisation_outside_the_scope_cannot_be_opened_and_the_denial_is_audited(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    _add_other_organisation(uow)
    with pytest.raises(DomainError) as outside:
        await service.view(ORG_ADMIN, "andere")
    with pytest.raises(DomainError) as no_reach:
        await service.organisations(GROUP_ADMIN)
    with pytest.raises(DomainError) as unknown:
        await service.view(SUPER, "nope")

    assert outside.value.code is ErrorCode.NOT_PERMITTED
    assert no_reach.value.code is ErrorCode.NOT_PERMITTED
    assert unknown.value.code is ErrorCode.ORGANISATION_NOT_FOUND
    assert [e.outcome for e in uow.state.audit] == [Outcome.DENIED] * 2


async def test_update_changes_name_and_locale_and_names_the_fields(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    changed = await service.update(SUPER, "demo", OrganisationSettings("Acme Demo", "en"))

    assert changed == ["default_locale", "name"]
    stored = uow.state.organisations[1]
    assert (stored.name, stored.slug, stored.default_locale) == ("Acme Demo", "demo", "en")
    assert uow.state.audit[-1].detail == "default_locale,name"  # field names, never values


async def test_update_keeps_the_branding(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    branding = Branding("Acme Demo", "#154273")
    uow.state.organisations[1] = replace(uow.state.organisations[1], branding=branding)

    await service.update(SUPER, "demo", OrganisationSettings("Nieuw", "nl"))

    assert uow.state.organisations[1].branding == branding


async def test_saving_the_same_settings_changes_nothing(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    assert await service.update(SUPER, "demo", OrganisationSettings("Demo-acme", "nl")) == []
    assert uow.state.audit == []


async def test_invalid_update_is_refused(service: OrganisationService) -> None:
    with pytest.raises(DomainError) as error:
        await service.update(SUPER, "demo", OrganisationSettings("Demo", "fr"))
    assert (error.value.code, error.value.field) == (
        ErrorCode.INVALID_CONFIGURATION,
        "default_locale",
    )


async def test_unknown_organisation(service: OrganisationService) -> None:
    with pytest.raises(DomainError) as read:
        await service.get(SUPER, "nope")
    with pytest.raises(DomainError) as updated:
        await service.update(SUPER, "nope", OrganisationSettings("X", "nl"))
    assert read.value.code is updated.value.code is ErrorCode.ORGANISATION_NOT_FOUND


def test_service_needs_at_least_one_locale(uow: InMemoryUnitOfWork) -> None:
    clock = FixedClock(NOW)
    with pytest.raises(ValueError, match="locale"):
        OrganisationService(uow, clock, AdminService(uow, clock), ())


# --- deleting (ADR 0084 point 4) -------------------------------------------------------------


async def test_deleting_an_organisation_with_alert_targets_tells_the_platforms_targets(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    async with uow.locked() as tx:
        address = "ops@voorbeeld.nl"
        await tx.add_alert_target(AlertTarget(None, 1, AlertChannelKind.EMAIL, address))
    await service.delete(SUPER, "demo", "Demo-ACME")

    event = uow.state.audit[-1]
    assert (event.action, event.reason, event.organisation) == (
        "protection.weakened",
        "alert_target_weakened",
        None,
    )


async def test_superuser_deletes_an_empty_organisation_by_typing_its_name(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    await service.delete(SUPER, "demo", " demo-ACME ")

    assert uow.state.organisations == {}
    assert 1 not in uow.state.organisation_slugs
    event = uow.state.audit[-1]
    assert (event.actor, event.action, event.outcome, event.organisation, event.detail) == (
        "s-1",
        "organisation.delete",
        Outcome.SUCCESS,
        "demo",
        "deleted",
    )


async def test_deleting_needs_the_exact_name_and_the_superuser(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    with pytest.raises(DomainError, match="confirmation_mismatch: confirmation"):
        await service.delete(SUPER, "demo", "Demo")
    with pytest.raises(DomainError, match="not_permitted"):
        await service.delete(ORG_ADMIN, "demo", "Demo-acme")

    assert 1 in uow.state.organisations


async def test_an_organisation_with_groups_or_api_clients_stays(
    service: OrganisationService, uow: InMemoryUnitOfWork
) -> None:
    uow.state.groups[1] = make_group(id=1, organisation_id=1, slug="demo", archived_at=NOW)

    with pytest.raises(DomainError, match="organisation_has_groups"):
        await service.delete(SUPER, "demo", "Demo-acme")
    assert (await service.occupancy(SUPER, "demo")).groups == 1

    del uow.state.groups[1]
    uow.state.api_clients["bot"] = ApiClient(
        1, "bot", "Bot", "demo", frozenset(), frozenset(), (), True, "h", NOW, NOW
    )
    with pytest.raises(DomainError, match="organisation_has_api_clients"):
        await service.delete(SUPER, "demo", "Demo-acme")
    assert (await service.occupancy(SUPER, "demo")).api_clients == 1
    assert 1 in uow.state.organisations
