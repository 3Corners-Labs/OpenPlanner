"""A heavy change waits until it is approved, and is then made once (ADR 0162 step 4)."""

import json
import re
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest

from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.integrations import secret_box
from app.admin.authz import RequirePermission
from app.config import Settings
from app.domain.api_access import ApiAccessService
from app.domain.authorization import Scope
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_changes import HeldChange, HeldKind, HeldState
from app.domain.staff_directory import DirectoryUser
from app.web.route_dependencies import all_routes, dependants
from tests.fakes.staff_directory import FakeStaffDirectory
from tests.support.admin_site import (
    ORG_ADMIN,
    SUPER,
    Site,
    audit_rows,
    goes_to_provider,
    post_form,
    principal,
    running_site,
    site_uow,
)
from tests.support.heavy_changes import (
    HEC_TOKEN,
    NEW_CLIENT,
    NEW_DESTINATION,
    PASSPHRASE,
    create_destination,
    export,
    plan,
    register_client,
    token_of,
)
from tests.support.organisation_login import LOGIN, register
from tests.support.organisation_providers import NEW_PROVIDER
from tests.support.settings import LOGIN_FORM

SECOND = principal("sub-second", "Tom Tweede", SUPER.roles, frozenset(), frozenset())
APPROVALS = "/admin/approvals"
WAITS = f"{APPROVALS}?done=change_waits"
TARGETS = "/admin/integrations/alerts/targets"
TARGET = {"kind": "email", "address": "ops@voorbeeld.nl", "min_level": "warning"}
DOCUMENT = "/admin/settings/configuration"

NEVER_WAITS = {
    "/admin/integrations/alerts/targets": "one more recipient sees more, not less",
    "/admin/organisations/{org}/integrations/alerts/targets": "as above",
    "/admin/integrations/alerts/targets/{target_id}/test": "sends a test, changes nothing",
    "/admin/organisations/{org}/integrations/alerts/targets/{target_id}/test": "as above",
    "/admin/logging/{destination_id}/test": "sends a test, changes nothing",
    "/admin/organisations/{org}/login/{idp_key}/test": "a test login, starts no session",
    "/admin/organisations/{org}/login/{idp_key}/domains/{claim_id}/verify": "looks a record up",
    "/admin/organisations/{org}/login/{idp_key}/rotate-key": "a new key of our own, no new access",
    "/admin/settings/configuration/plan": "shows a plan, changes nothing",
    "/admin/organisations/{org}/configuration/plan": "shows a plan, changes nothing",
    "/admin/staff/{member_id}/suspend": "takes access away",
    "/admin/staff/directory/grants/remove": "takes access away",
    "/admin/staff/directory/email/form": "shows a form",
    "/admin/approvals/{change_id}/approve": "is the approval",
    "/admin/approvals/{change_id}/carry-out": "carries out what was approved",
}
"""Every other route that asks for a real login, and why nothing waits there."""


def user(key: str, *grants: str, enabled: bool = True) -> DirectoryUser:
    held = frozenset(f"openplanner:{g}" for g in grants)
    return DirectoryUser(key, key, f"{key}@voorbeeld.nl", "A", "B", enabled, held, True)


@pytest.fixture
async def prepared(settings: Settings, admin_db: str) -> AsyncIterator[Site]:
    """The site with one of everything, a second superuser, and no approval chosen yet."""
    directory = FakeStaffDirectory([user("kc-root", "superuser"), user("kc-a", "org_admin:demo")])
    async with running_site(settings, admin_db, directory=directory) as site:
        await site.login_as(SECOND)
        await site.login_as(SUPER)
        async with site_uow(site).locked() as tx:
            for who in (SUPER, SECOND):
                known = await tx.get_staff(who.subject)
                assert known is not None
                await tx.save_staff(replace(known, email=f"{who.subject}@voorbeeld.nl"))
        yield site


async def choose(site: Site, mode: str) -> None:
    """Store the choice, as another process would."""
    async with site_uow(site).locked() as tx:
        await tx.save_platform_setting("heavy_change_approval", mode, site.clock.now(), None)
        await tx.bump_settings_version()


async def held(site: Site) -> list[HeldChange]:
    box = secret_box(site.app.state.settings)  # what waits is sealed
    async with SqlUnitOfWork(site.app.state.engine, box).read() as tx:
        return await tx.held_changes()


async def approved_by_second(site: Site, change_id: int | None) -> None:
    other = site.browser()
    await other.login_as(SECOND)
    async with site_uow(site).locked() as tx:  # a login without an address clears it
        known = await tx.get_staff(SECOND.subject)
        assert known is not None
        await tx.save_staff(replace(known, email="tweede@voorbeeld.nl"))
    done = await post_form(other, f"{APPROVALS}/{change_id}/approve")
    assert done.headers["location"] == f"{APPROVALS}?done=change_approved", done.text


async def carry_out(site: Site, change_id: int | None, **form: str):  # type: ignore[no-untyped-def]
    return await post_form(site, f"{APPROVALS}/{change_id}/carry-out", form)


async def test_every_heavy_route_waits_or_says_why_not(
    prepared: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Drive every heavy change with approval on: nothing is made, and every kind waits."""
    site = prepared
    monkeypatch.setattr("app.domain.held_change_service.MAX_PER_DAY", 99)
    destination = await create_destination(site)
    provider = await register(site)
    await post_form(site, f"{provider}/domains", {"domain": "acme.example"})
    client_id, _secret = await register_client(site)
    await post_form(site, TARGETS, TARGET)
    async with site_uow(site).read() as tx:
        (target,) = await tx.all_alert_targets()
        second = await tx.get_staff(SECOND.subject)
    assert second is not None
    page = (await site.client.get(provider)).text
    (claim_id,) = set(re.findall(r"/domains/(\d+)/", page))
    site.app.state.bot_tokens.tokens = {}
    document = await export(site)
    document["organisations"][0]["api_clients"] = []  # type: ignore[index]
    await choose(site, "two_people")
    root, on = {"subject": "kc-root"}, {"enabled": "on"}
    member = f"/admin/staff/{second.id}"
    client = f"/admin/api/clients/{client_id}"
    grant = {"subject": "kc-a", "role": "superuser"}
    invite = {
        "email": "n@voorbeeld.nl",
        "first_name": "N",
        "last_name": "N",
        "role": "superuser",
        "user_name": "nn",
    }
    calls: list[tuple[HeldKind, str, dict[str, str]]] = [
        (HeldKind.LOG_DESTINATION_CREATE, "/admin/logging", {**NEW_DESTINATION, "name": "B"}),
        (HeldKind.LOG_DESTINATION_UPDATE, destination, NEW_DESTINATION),
        (HeldKind.LOG_DESTINATION_ENABLE, f"{destination}/enable", on),
        (HeldKind.LOG_DESTINATION_DISABLE, f"{destination}/enable", {}),
        (HeldKind.LOG_DESTINATION_DELETE, f"{destination}/delete", {}),
        (HeldKind.ALERT_TARGET_REMOVE, f"{TARGETS}/{target.id}/remove", {}),
        (HeldKind.PROVIDER_CREATE, LOGIN, {**NEW_PROVIDER, "key": "org-b"}),
        (HeldKind.PROVIDER_UPDATE, provider, {**NEW_PROVIDER, "name": "Anders"}),
        (HeldKind.PROVIDER_ENABLE, f"{provider}/enable", on),
        (HeldKind.PROVIDER_DELETE, f"{provider}/delete", {}),
        (HeldKind.LOGIN_DOMAIN_CLAIM, f"{provider}/domains", {"domain": "b.example"}),
        (HeldKind.LOGIN_DOMAIN_REMOVE, f"{provider}/domains/{claim_id}/remove", {}),
        (HeldKind.LOGIN_MAPPING_CHANGE, "/admin/settings/login/test", LOGIN_FORM),
        (HeldKind.SUPERUSER_INVITE, "/admin/staff/invite", invite),
        (HeldKind.SUPERUSER_GRANT, "/admin/staff/directory/grants/add", grant),
        (HeldKind.SUPERUSER_ENABLE, "/admin/staff/directory/enabled", {**root, "enabled": "yes"}),
        (HeldKind.SUPERUSER_ADDRESS, "/admin/staff/directory/email", {**root, "email": "x@y.nl"}),
        (HeldKind.SUPERUSER_RESET, "/admin/staff/directory/reset", root),
        (HeldKind.SUPERUSER_REINSTATE, f"{member}/reinstate", {}),
        (HeldKind.SUPERUSER_ERASE, f"{member}/erase", {}),
        (HeldKind.API_CLIENT_CREATE, "/admin/api/clients", NEW_CLIENT),
        (HeldKind.API_CLIENT_UPDATE, client, {**NEW_CLIENT, "name": "Anders"}),
        (HeldKind.API_CLIENT_ROTATE, f"{client}/rotate", {"lifetime_days": "90"}),
        (HeldKind.API_CLIENT_ENABLE, f"{client}/enable", on),
        (
            HeldKind.CONFIGURATION_EXPORT,
            f"{DOCUMENT}/export",
            {"secrets": "yes", "passphrase": PASSPHRASE, "passphrase_repeat": PASSPHRASE},
        ),
        (
            HeldKind.APPROVAL_LOOSEN,
            "/admin/settings/heavy_change_approval",
            {"value": "one_administrator"},
        ),
    ]

    for kind, path, form in calls:
        before = len(await held(site))
        answer = await post_form(site, path, form)
        assert answer.headers.get("location") == WAITS, (kind, answer.status_code)
        kept = await held(site)
        assert (len(kept), kept[0].kind) == (before + 1, kind)

    elsewhere = {
        HeldKind.ALERT_BOT_CHANGE,
        HeldKind.API_ENABLE,
        HeldKind.CONFIGURATION_APPLY,
        HeldKind.MAIL_SERVER_CHANGE,
        HeldKind.ORGANISATION_DELETE,
    }
    assert {kind for kind, _, _ in calls} | elsewhere == set(HeldKind)
    page = (await site.client.get(APPROVALS)).text
    assert HEC_TOKEN not in page  # a secret is named, never shown
    assert "Een nieuwe geheime waarde" in page
    assert PASSPHRASE not in " ".join(c.request.body for c in await held(site) if c.request)
    driven = [path for _, path, _ in calls]
    heavy = [r for r in all_routes(site.app.routes) if "POST" in r.methods and _proves(r)]
    assert len(heavy) > 30
    unexplained = [
        route.path
        for route in heavy
        if route.path not in NEVER_WAITS
        and not any(route.path_regex.match(path) for path in driven)
        and "/organisations/{org}/" not in route.path  # the same handler as the platform's route
    ]
    assert sorted(unexplained) == ["/admin/integrations/alerts/bot", f"{DOCUMENT}/apply"]  # below


def _proves(route: object) -> bool:
    calls = [d.call for d in dependants(route.dependant)]  # type: ignore[attr-defined]
    return any(isinstance(c, RequirePermission) and c.proof is not None for c in calls)


async def test_nothing_waits_until_somebody_chose_who_approves(prepared: Site) -> None:
    await create_destination(prepared)

    page = (await prepared.client.get(APPROVALS)).text
    status = (await prepared.client.get("/admin/settings")).text

    assert await held(prepared) == []
    assert "Ze gaan nu meteen door" in page
    assert "Kies wie goedkeurt" in status


async def test_a_second_person_approves_and_the_proposer_makes_the_change(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")
    await post_form(site, "/admin/logging", NEW_DESTINATION)
    (waiting,) = await held(site)
    assert (await carry_out(site, waiting.id)).status_code == 409
    own = await post_form(site, f"{APPROVALS}/{waiting.id}/approve")
    assert own.status_code == 409
    assert "Dat moet iemand anders doen" in own.text
    assert "Splunk production" not in (await site.client.get("/admin/logging")).text

    await approved_by_second(site, waiting.id)
    made = await carry_out(site, waiting.id)

    assert re.fullmatch(r"/admin/logging/\d+\?done=logging_created", made.headers["location"])
    assert "Splunk production" in (await site.client.get("/admin/logging")).text
    (over,) = await held(site)
    assert (over.state, over.request) == (HeldState.CARRIED_OUT, None)
    assert (await carry_out(site, waiting.id)).status_code == 409  # once
    actions = [row[1] for row in await audit_rows(site)]
    assert [a for a in reversed(actions) if a.startswith("heavy_change.")] == [
        "heavy_change.proposed",
        "heavy_change.approved",
        "heavy_change.carried_out",
    ]


async def test_a_refusal_at_the_end_puts_the_change_back(prepared: Site) -> None:
    site = prepared
    await create_destination(site)
    await choose(site, "two_people")
    await post_form(site, "/admin/logging", NEW_DESTINATION)  # the name is taken
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)

    refused = await carry_out(site, waiting.id)

    assert refused.status_code == 409
    assert "niet uitgevoerd en staat nog open" in refused.text
    assert "Er is al een logbestemming met deze naam." in refused.text
    assert (await held(site))[0].state is HeldState.APPROVED


async def test_approving_and_carrying_out_need_a_real_login(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")
    await post_form(site, "/admin/logging", NEW_DESTINATION)
    (waiting,) = await held(site)
    other = site.browser()
    await other.login_through_sso(SECOND)

    assert goes_to_provider(await post_form(other, f"{APPROVALS}/{waiting.id}/approve"))
    assert goes_to_provider(await carry_out(other, waiting.id))
    stopped = await post_form(other, f"{APPROVALS}/{waiting.id}/stop")
    assert stopped.headers["location"] == f"{APPROVALS}?done=change_stopped"


async def test_an_organisation_admin_sees_and_does_nothing_here(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")
    await post_form(site, "/admin/logging", NEW_DESTINATION)
    (waiting,) = await held(site)
    await site.login_as(ORG_ADMIN)

    assert (await site.client.get(APPROVALS)).status_code == 403
    for action in ("approve", "stop", "carry-out"):
        answer = await post_form(site, f"{APPROVALS}/{waiting.id}/{action}")
        assert answer.status_code == 403


async def test_taking_access_away_never_waits(prepared: Site) -> None:
    site = prepared
    provider = await register(site)
    client_id, _ = await register_client(site)
    await choose(site, "two_people")

    for path, form in (
        (f"{provider}/enable", {}),
        (f"/admin/api/clients/{client_id}/enable", {}),
        (f"/admin/api/clients/{client_id}/revoke", {}),
        ("/admin/staff/directory/enabled", {"subject": "kc-root"}),
        (TARGETS, TARGET),
    ):
        answer = await post_form(site, path, form)
        assert answer.status_code == 303
        assert answer.headers["location"] != WAITS, path

    assert await held(site) == []


async def test_an_address_with_a_typing_error_is_refused_at_once(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")
    new = {"role": "superuser", "email": "no address", "first_name": "A", "last_name": "B"}

    for path, form in (
        ("/admin/staff/directory/email", {"subject": "kc-root", "email": "no address"}),
        ("/admin/staff/invite", new),
    ):
        assert (await post_form(site, path, form)).status_code == 422, path

    assert await held(site) == []


async def test_a_change_of_somebody_who_is_no_superuser_does_not_wait(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")

    answer = await post_form(
        site, "/admin/staff/directory/email", {"subject": "kc-a", "email": "nieuw@voorbeeld.nl"}
    )

    assert answer.headers["location"] != WAITS
    assert await held(site) == []


def _only_destinations(document: dict[str, object]) -> dict[str, object]:
    """Return the document with only its log destinations, which take more lines from now on."""
    kept = {k: v for k, v in document.items() if not isinstance(v, list | dict)}
    destinations = json.loads(json.dumps(document["platform"]["log_destinations"]))  # type: ignore[index]
    destinations[0]["min_level"] = "info"
    return {**kept, "platform": {"log_destinations": destinations}}


async def test_a_document_waits_for_what_it_does_and_survives_another_change(
    prepared: Site,
) -> None:
    site = prepared
    await create_destination(site)
    document = await export(site)
    document = _only_destinations(document)
    await choose(site, "two_people")
    token = token_of((await plan(site, document)).text)

    waits = await post_form(site, f"{DOCUMENT}/apply", {"token": token})

    assert waits.headers["location"] == WAITS
    (waiting,) = await held(site)
    assert waiting.kind is HeldKind.CONFIGURATION_APPLY
    await approved_by_second(site, waiting.id)
    await post_form(site, "/admin/settings/audit_retention_days", {"value": "400"})  # a new version

    made = await carry_out(site, waiting.id)

    assert "configuration_applied" in made.headers["location"]
    changed = (await export(site))["platform"]["log_destinations"]  # type: ignore[index]
    assert [d["min_level"] for d in changed] == ["info"]  # type: ignore[attr-defined]


async def test_a_document_that_does_something_else_by_now_is_refused(prepared: Site) -> None:
    site = prepared
    destination = await create_destination(site)
    document = await export(site)
    document = _only_destinations(document)
    await choose(site, "two_people")
    token = token_of((await plan(site, document)).text)
    await post_form(site, f"{DOCUMENT}/apply", {"token": token})
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)
    await choose(site, "none")
    await post_form(site, f"{destination}/delete")
    await choose(site, "two_people")

    refused = await carry_out(site, waiting.id)

    assert refused.status_code == 409
    assert "log_destinations" not in (await export(site))["platform"]  # type: ignore[operator]


async def test_an_ordinary_document_does_not_wait(prepared: Site) -> None:
    site = prepared
    document = await export(site)
    demo = next(o for o in document["organisations"] if o["slug"] == "demo")  # type: ignore[attr-defined]
    demo["name"] = "Hernoemd"
    await choose(site, "two_people")
    token = token_of((await plan(site, document)).text)

    done = await post_form(site, f"{DOCUMENT}/apply", {"token": token})

    assert "configuration_applied" in done.headers["location"]


async def test_the_passphrase_of_an_export_is_typed_again(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")
    form = {"secrets": "yes", "passphrase": PASSPHRASE, "passphrase_repeat": PASSPHRASE}
    await post_form(site, f"{DOCUMENT}/export", form)
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)
    assert 'name="passphrase_repeat"' in (await site.client.get(APPROVALS)).text

    wrong = await carry_out(site, waiting.id, passphrase=PASSPHRASE, passphrase_repeat="iets")
    assert wrong.status_code == 409
    assert "De twee wachtwoordzinnen zijn niet gelijk." in wrong.text
    right = await carry_out(site, waiting.id, passphrase=PASSPHRASE, passphrase_repeat=PASSPHRASE)

    assert right.status_code == 200
    assert right.headers["content-disposition"].startswith("attachment")
    assert json.loads(right.content)["organisations"]


async def test_a_new_secret_is_shown_once_to_who_carries_it_out(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")
    await post_form(site, "/admin/api/clients", NEW_CLIENT)
    (waiting,) = await held(site)
    assert waiting.organisation == "demo"
    await approved_by_second(site, waiting.id)

    made = await carry_out(site, waiting.id)

    assert re.search(r"ops_[A-Za-z0-9_-]+", made.text)
    assert made.headers["cache-control"] == "no-store"


async def test_who_lost_the_right_cannot_carry_it_out(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")
    await post_form(site, "/admin/logging", NEW_DESTINATION)
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)
    former = principal(SUPER.subject, "Sanne", ORG_ADMIN.roles, frozenset({"demo"}), frozenset())
    await site.login_as(former)

    assert (await carry_out(site, waiting.id)).status_code == 403
    assert (await held(site))[0].state is HeldState.APPROVED


async def test_the_api_the_bot_and_an_organisation_wait_too(prepared: Site) -> None:
    site = prepared
    async with site_uow(site).locked() as tx:
        settings = await tx.get_api_settings()
        await tx.save_api_settings(replace(settings, enabled=False))
    bot = "/admin/integrations/alerts/bot"
    first = await post_form(site, bot, {"token": "a" * 64})
    assert "alert_bot_saved" in first.headers["location"], first.headers["location"]
    empty = {"name": "Leeg", "slug": "leeg", "default_locale": "nl"}
    await post_form(site, "/admin/organisations", empty)
    await choose(site, "two_people")

    for path, form in (
        ("/admin/api/settings", {"enabled": "on"}),
        (bot, {"token": "b" * 64}),
        ("/admin/organisations/leeg/delete", {"confirmation": "Leeg"}),
    ):
        answer = await post_form(site, path, form)
        assert answer.headers.get("location") == WAITS, (path, answer.status_code)
    typo = await post_form(site, "/admin/organisations/leeg/delete", {"confirmation": "Vol"})
    assert typo.status_code == 422

    assert {c.kind for c in await held(site)} == {
        HeldKind.API_ENABLE,
        HeldKind.ALERT_BOT_CHANGE,
        HeldKind.ORGANISATION_DELETE,
    }


async def test_the_api_switched_off_meanwhile_does_not_come_on_without_approval(
    prepared: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = prepared
    await post_form(site, "/admin/api/settings", {"enabled": "on"})
    await choose(site, "two_people")
    service: ApiAccessService = site.app.state.api_access
    save = service.save_settings

    async def switched_off_first(*args: Any, **values: Any) -> list[str]:
        await save(SUPER, enabled=False, docs_public=False)
        return await save(*args, **values)

    monkeypatch.setattr(service, "save_settings", switched_off_first)
    answer = await post_form(site, "/admin/api/settings", {"enabled": "on"})

    assert "done=unchanged" in answer.headers["location"]
    assert (await service.settings()).enabled is False
    assert (await post_form(site, "/admin/api/settings", {"enabled": "on"})).headers[
        "location"
    ] == WAITS


async def test_the_choice_needs_somebody_who_can_approve_and_never_ends_here(
    prepared: Site,
) -> None:
    site = prepared
    path = "/admin/settings/heavy_change_approval"

    lonely = await post_form(site, path, {"value": "one_administrator"})
    assert "moet eerst minstens één ontvanger" in lonely.text
    chosen = await post_form(site, path, {"value": "two_people"})
    assert chosen.status_code == 303
    off = await post_form(site, path, {"value": "none"})
    assert "kan hier niet uit" in off.text
    reset = await post_form(site, f"{path}/reset")
    assert "kan hier niet uit" in reset.text


async def test_a_shorter_wait_waits_itself_with_the_whole_form(prepared: Site) -> None:
    site = prepared
    await choose(site, "one_administrator")

    longer = await post_form(site, "/admin/settings/heavy_change_wait_hours", {"value": "48"})
    assert longer.headers["location"] != WAITS
    shorter = await post_form(
        site,
        "/admin/settings/topic/admin_session",
        {"heavy_change_wait_hours": "4", "admin_idle_minutes": "30"},
    )

    assert shorter.headers["location"] == WAITS
    (waiting,) = await held(site)
    assert waiting.request is not None
    assert {line.after for line in waiting.request.lines} == {"4", "30"}
    site.clock.advance(timedelta(minutes=1))
    assert "Openstaande wijzigingen: 1" in (await site.client.get("/admin/")).text


@pytest.mark.parametrize(
    ("path", "form"),
    [
        ("/admin/settings/heavy_change_approval", {"value": "ONE_ADMINISTRATOR"}),
        ("/admin/settings/heavy_change_approval", {"value": " One_Administrator "}),
        ("/admin/settings/heavy_change_wait_hours", {"value": "+4"}),
        ("/admin/settings/topic/admin_session", {"heavy_change_wait_hours": "0_4"}),
        ("/admin/settings/topic/admin_session", {"heavy_change_approval": "ONE_ADMINISTRATOR"}),
    ],
)
async def test_another_spelling_does_not_get_past_the_approval(
    prepared: Site, path: str, form: dict[str, str]
) -> None:
    site = prepared
    await choose(site, "two_people")

    answer = await post_form(site, path, form)

    assert answer.headers["location"] == WAITS
    policy = site.app.state.held_change_service.policy
    assert (policy.mode, policy.wait) == ("two_people", timedelta(hours=24))
    page = (await site.client.get(APPROVALS)).text
    assert "Eén beheerder" in page or "<td>4</td>" in page


async def test_the_approver_sees_what_a_form_leaves_out(prepared: Site) -> None:
    """What is saved is shown, not what was posted: a missing field falls back to a default."""
    site = prepared
    provider = await register(site)
    strict = {**NEW_PROVIDER, "mfa_policy": "require", "mfa_amr_values": "mfa otp"}
    assert (await post_form(site, provider, strict)).status_code == 303
    destination = await create_destination(site)
    await choose(site, "two_people")
    without = {k: v for k, v in strict.items() if not k.startswith("mfa")}

    await post_form(site, provider, {**without, "name": "Tikfout hersteld"})
    await post_form(site, destination, {**NEW_DESTINATION, "index": ""})

    index, provider_change = await held(site)
    assert provider_change.request is not None
    assert index.request is not None
    shown = {line.label: line for line in provider_change.request.lines}
    assert shown["admin.idp.mfa_policy"].before == "admin.idp.mfa.require"
    assert shown["admin.idp.mfa_policy"].after == "admin.idp.mfa.record"
    assert shown["admin.idp.mfa_amr_values"].before == "mfa otp"
    assert "admin.logging.index" in {line.label for line in index.request.lines}


async def test_a_change_of_the_mail_server_waits_also_the_first(prepared: Site) -> None:
    """The messages that a change waits travel by it, and a first one can follow a removed one."""
    site = prepared
    await choose(site, "one_administrator")
    host = "/admin/settings/smtp_host"
    for path, form in (
        (host, {"value": "sink.voorbeeld.nl"}),
        ("/admin/settings/smtp_password", {"value": "geheim-van-de-mail"}),
        ("/admin/settings/topic/mail", {"smtp_host": "a.voorbeeld.nl", "smtp_port": "2525"}),
    ):
        answer = await post_form(site, path, form)
        assert answer.headers.get("location") == WAITS, (path, answer.status_code)

    assert {c.kind for c in await held(site)} == {HeldKind.MAIL_SERVER_CHANGE}
    assert "geheim-van-de-mail" not in (await site.client.get(APPROVALS)).text


async def test_an_approved_mail_server_is_carried_out(prepared: Site) -> None:
    site = prepared
    await post_form(site, "/admin/settings/smtp_host", {"value": "mail.voorbeeld.nl"})
    await choose(site, "two_people")
    await post_form(site, "/admin/settings/smtp_host", {"value": "nieuw.voorbeeld.nl"})
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)

    made = await carry_out(site, waiting.id)

    assert made.status_code == 303, made.text
    await site.app.state.live_settings.refresh()
    assert site.app.state.live_settings.settings.smtp_host == "nieuw.voorbeeld.nl"


async def test_a_person_who_changed_since_the_approval_does_not_become_superuser(
    prepared: Site,
) -> None:
    site = prepared
    await choose(site, "two_people")
    person = {"subject": "kc-a"}
    await post_form(site, "/admin/staff/directory/grants/add", {**person, "role": "superuser"})
    (waiting,) = await held(site)
    assert "kc-a@voorbeeld.nl" in (await site.client.get(APPROVALS)).text
    await approved_by_second(site, waiting.id)
    moved = {**person, "email": "ander@voorbeeld.nl"}
    await post_form(site, "/admin/staff/directory/email", moved)

    refused = await carry_out(site, waiting.id)

    assert refused.status_code == 409
    assert "niet meer wat er is goedgekeurd" in refused.text
    assert (await held(site))[0].state is HeldState.APPROVED


async def test_a_refusal_of_the_directory_is_not_a_change_that_was_made(
    prepared: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its page has status 200, and a removed person answers with a redirect."""
    site = prepared
    await choose(site, "two_people")
    grant = {"subject": "kc-a", "role": "superuser"}
    await post_form(site, "/admin/staff/directory/grants/add", grant)
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)
    service = site.app.state.staff_directory_service

    async def away(*_: object) -> None:
        raise DomainError(ErrorCode.STAFF_DIRECTORY_UNAVAILABLE)

    async def nobody(*_: object) -> None:
        return None

    monkeypatch.setattr(service, "set_grants", away)
    refused = await carry_out(site, waiting.id)
    assert refused.status_code == 409
    monkeypatch.setattr(service, "person", nobody)
    gone = await carry_out(site, waiting.id)
    assert gone.status_code == 409

    assert (await held(site))[0].state is HeldState.APPROVED
    assert "heavy_change.carried_out" not in [row[1] for row in await audit_rows(site)]


async def test_nothing_goes_on_about_a_person_the_directory_does_not_show(
    prepared: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = prepared
    await choose(site, "two_people")

    async def nobody(*_: object) -> None:
        return None

    monkeypatch.setattr(site.app.state.staff_directory_service, "person", nobody)
    answer = await post_form(site, "/admin/staff/directory/reset", {"subject": "kc-root"})

    assert answer.status_code == 409


async def test_who_approves_a_document_sees_the_values(prepared: Site) -> None:
    site = prepared
    await create_destination(site)
    document = _only_destinations(await export(site))
    await choose(site, "two_people")
    token = token_of((await plan(site, document)).text)

    await post_form(site, f"{DOCUMENT}/apply", {"token": token})

    (waiting,) = await held(site)
    assert waiting.request is not None
    (line,) = waiting.request.lines
    assert line.detail == "log_destination Splunk production: min_level"
    assert (line.before, line.after) == ("warning", "info")


async def test_a_document_whose_old_value_changed_is_not_what_was_approved(prepared: Site) -> None:
    """The approver saw *from warning to info*; from error to info is another change."""
    site = prepared
    destination = await create_destination(site)
    document = _only_destinations(await export(site))
    await choose(site, "two_people")
    token = token_of((await plan(site, document)).text)
    await post_form(site, f"{DOCUMENT}/apply", {"token": token})
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)
    async with site_uow(site).locked() as tx:
        (stored,) = await tx.list_log_destinations(Scope(everything=True))
        await tx.save_log_destination(replace(stored, min_level="error"), None)

    refused = await carry_out(site, waiting.id)

    assert destination
    assert refused.status_code == 409
    assert "niet meer wat er is goedgekeurd" in refused.text


async def test_an_approval_counts_for_its_own_kind_only(
    prepared: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A route that turns out to do another heavy change does not start a new proposal."""
    site = prepared
    destination = await create_destination(site)
    await choose(site, "two_people")
    await post_form(site, f"{destination}/delete", {})
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)
    service = site.app.state.held_change_service
    claim = service.claim

    async def other_kind(*args: Any) -> HeldChange:
        return replace(await claim(*args), kind=HeldKind.LOG_DESTINATION_CREATE)

    monkeypatch.setattr(service, "claim", other_kind)

    refused = await carry_out(site, waiting.id)

    assert refused.status_code == 409
    assert len(await held(site)) == 1


async def test_an_account_that_was_taken_over_first_is_seen(prepared: Site) -> None:
    """The address is back as it was, but the person never confirmed it again."""
    site = prepared
    await choose(site, "two_people")
    users = site.app.state.staff_directory_service._directory.users
    person, old = {"subject": "kc-a"}, users["kc-a"].email
    grant = {**person, "role": "superuser"}
    for address in ("ander@voorbeeld.nl", old):
        await post_form(site, "/admin/staff/directory/email", {**person, "email": address})

    await post_form(site, "/admin/staff/directory/grants/add", grant)

    assert "Nee, vraag het na bij de persoon zelf" in (await site.client.get(APPROVALS)).text


async def test_an_account_whose_mail_failed_was_made(prepared: Site) -> None:
    """The directory writes first and mails after: open again, it would hide a new superuser."""
    site = prepared
    await choose(site, "two_people")
    new = {
        "email": "nieuw@voorbeeld.nl",
        "first_name": "Nico",
        "last_name": "Nieuw",
        "role": "superuser",
    }
    await post_form(site, "/admin/staff/invite", new)
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)
    directory = site.app.state.staff_directory_service._directory
    directory.mail_fails = True

    answer = await carry_out(site, waiting.id)

    assert "nieuw@voorbeeld.nl" in {u.email for u in directory.users.values()}
    assert (await held(site))[0].state is HeldState.CARRIED_OUT
    assert "niet uitgevoerd" not in answer.text


async def test_a_client_that_may_come_from_anywhere_says_so(prepared: Site) -> None:
    site = prepared
    await choose(site, "two_people")

    await post_form(site, "/admin/api/clients", {**NEW_CLIENT, "networks": "", "groups": ""})

    assert "elk adres" in (await site.client.get(APPROVALS)).text


async def test_a_reset_whose_mail_failed_was_not_made(prepared: Site) -> None:
    """Of a new password the mail is all there is, so the approval is not used up."""
    site = prepared
    await choose(site, "two_people")
    await post_form(site, "/admin/staff/directory/reset", {"subject": "kc-root"})
    (waiting,) = await held(site)
    await approved_by_second(site, waiting.id)
    site.app.state.staff_directory_service._directory.mail_fails = True

    answer = await carry_out(site, waiting.id)

    assert answer.status_code == 409
    assert (await held(site))[0].state is HeldState.APPROVED
