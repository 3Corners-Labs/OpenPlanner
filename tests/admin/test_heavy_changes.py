"""A heavy change needs a login the person really made (ADR 0162 point 5).

The login the provider answers by itself (single sign-on) is what a stolen session or an unlocked
laptop still gets, so it opens the portal but none of these changes.
"""

from datetime import timedelta
from typing import Any

import pytest
from fastapi.routing import APIRoute

from app.admin.authz import Proof, RequirePermission
from app.domain.api_access import ApiAccessService
from app.domain.authorization import Permission
from app.web.route_dependencies import all_routes, dependants
from tests.support.admin_site import (
    ORG_ADMIN,
    SUPER,
    Site,
    audit_events,
    goes_to_provider,
    post_form,
    set_settings,
)
from tests.support.settings import LOGIN_FORM

TARGETS = "/admin/integrations/alerts/targets"
TARGET = {"kind": "email", "address": "ops@voorbeeld.nl", "min_level": "warning"}
CALLBACK = {"code": "c", "state": "state-1"}

EVERYONE = {
    Permission.IDENTITY_PROVIDERS_MANAGE,
    Permission.LOGGING_MANAGE,
    Permission.ORGANISATION_DELETE,
}
"""Every route of these permissions is a heavy one."""

SUPERUSER = {Permission.STAFF_MANAGE, Permission.STAFF_RESET_PASSWORD, Permission.STAFF_ERASE}
"""A superuser changes anybody's rights with these; ending sessions or
changing the name on screen touches no right."""

HEAVY_PATHS = ("/alerts/targets", "/alerts/bot", "/configuration/")
"""Heavy routes that share their permission with ordinary changes."""

API_ACCESS = {
    "GET /admin/api/clients/new",
    "POST /admin/api/clients",
    "POST /admin/api/clients/{client_id}",
    "POST /admin/api/clients/{client_id}/rotate",
}
"""What lets a machine in, which may then export the configuration."""


APPROVALS = {
    "POST /admin/approvals/{change_id}/approve",
    "POST /admin/approvals/{change_id}/carry-out",
}
"""Approving and carrying out a heavy change (ADR 0162 point 6); stopping one is no heavy change."""


def _declared(route: APIRoute) -> RequirePermission | None:
    calls = [d.call for d in dependants(route.dependant)]
    return next((c for c in calls if isinstance(c, RequirePermission)), None)


def _expected(name: str, declared: RequirePermission) -> Proof | None:
    if declared.permission in EVERYONE or name in API_ACCESS | APPROVALS:
        return Proof.EVERYONE
    if name.startswith("POST") and any(part in name for part in HEAVY_PATHS):
        return Proof.EVERYONE
    if declared.permission in SUPERUSER and not name.endswith(("/sessions/end", "/screen-name")):
        return Proof.SUPERUSER
    return None


async def test_every_heavy_route_asks_for_a_real_login_and_no_other_does(site: Site) -> None:
    found = {
        f"{method} {route.path}": declared
        for route in all_routes(site.app.routes)
        if (declared := _declared(route)) is not None
        for method in route.methods
    }

    wrong = {name for name, d in found.items() if d.proof is not _expected(name, d)}

    assert wrong == set()
    assert found.keys() >= API_ACCESS
    assert {f"POST {TARGETS}", "POST /admin/settings/configuration/export"} <= found.keys()


async def test_single_sign_on_is_not_enough_and_the_change_waits(site: Site) -> None:
    await site.login_through_sso(SUPER)

    asked = await site.client.post(
        TARGETS,
        data=TARGET,
        headers={"sec-fetch-site": "same-origin", "referer": "http://test/admin/integrations"},
    )

    assert goes_to_provider(asked)
    assert site.idp.fresh[-1] is True
    site.idp.authenticated_at = site.clock.now()
    back = await site.client.get("/admin/callback", params=CALLBACK)
    assert back.headers["location"] == "/admin/integrations?done=login_first"
    page = (await site.client.get(back.headers["location"])).text
    assert "is nog niet gebeurd" in page
    assert "ops@voorbeeld.nl" not in page
    done = await post_form(site, TARGETS, TARGET)
    assert "done=alert_target_added" in done.headers["location"]


async def test_a_provider_that_answers_by_itself_is_refused_and_nothing_changes(
    site: Site,
) -> None:
    await site.login_through_sso(SUPER)
    await post_form(site, TARGETS, TARGET)

    refused = await site.client.get("/admin/callback", params=CALLBACK)

    assert refused.status_code == 401
    assert (await audit_events(site))[-1][3] == "login_not_proven"
    page = await site.client.get("/admin/integrations")  # the ordinary session goes on
    assert page.status_code == 200
    assert "ops@voorbeeld.nl" not in page.text


async def test_a_real_login_counts_as_long_as_a_login_counts_for_a_change(site: Site) -> None:
    await site.login_as(SUPER)
    await site.age_login("/admin/integrations")
    # An ordinary login in between keeps the session going and proves nothing new.
    await site.login_through_sso(SUPER)

    assert goes_to_provider(await post_form(site, TARGETS, TARGET))


async def test_a_second_browser_does_not_share_the_proof(site: Site) -> None:
    await site.login_as(SUPER)
    other = site.browser()
    await other.login_through_sso(SUPER)

    assert goes_to_provider(await post_form(other, TARGETS, TARGET))
    assert (await post_form(site, TARGETS, TARGET)).status_code == 303


async def test_who_may_not_make_the_change_is_refused_and_not_sent_to_log_in(site: Site) -> None:
    await site.login_through_sso(ORG_ADMIN)

    assert (await post_form(site, TARGETS, TARGET)).status_code == 403


async def test_a_superuser_is_asked_before_changing_staff_an_organisation_admin_is_not(
    site: Site,
) -> None:
    path = "/admin/staff/directory/enabled"
    await site.login_through_sso(ORG_ADMIN)
    assert not goes_to_provider(await post_form(site, path, {"subject": "x"}))
    assert "/admin/login?proof=1" not in (await site.client.get("/admin/staff/1")).text
    await site.age_login("/admin/staff")
    late = await post_form(site, path, {"subject": "x"})
    assert late.headers["location"].startswith("/admin/login?next=")  # still a recent login

    await site.login_through_sso(SUPER)

    assert goes_to_provider(await post_form(site, path, {"subject": "x"}))
    assert "/admin/login?proof=1" in (await site.client.get("/admin/staff/1")).text


@pytest.mark.parametrize(
    ("answered", "page"),
    [
        ("/admin/staff/directory/email/form", "/admin/staff"),
        ("/admin/settings/configuration/plan", "/admin/settings/package"),
        ("/admin/settings/admin_reauth_minutes", "/admin/settings/values"),
        ("/admin/organisations/demo/login/_check", "/admin/organisations/demo/login"),
        ("/admin/organisations/demo/configuration/plan", "/admin/organisations/demo/configuration"),
    ],
)
async def test_the_login_returns_to_a_page_that_opens_and_says_nothing_was_saved(
    site: Site, answered: str, page: str
) -> None:
    """The form may stand on the answer to a POST, whose address a login cannot return to."""
    await site.login_through_sso(SUPER)
    referer = {"sec-fetch-site": "same-origin", "referer": f"http://test{answered}"}
    await site.client.post(TARGETS, data=TARGET, headers=referer)
    site.idp.authenticated_at = site.clock.now()

    back = await site.client.get("/admin/callback", params=CALLBACK)

    assert back.headers["location"] == f"{page}?done=login_first"
    shown = await site.client.get(back.headers["location"])
    assert shown.status_code == 200
    assert "is nog niet gebeurd" in shown.text


async def test_switching_access_on_waits_for_the_login_and_switching_it_off_does_not(
    site: Site,
) -> None:
    await site.login_through_sso(SUPER)

    for path in ("/admin/api/settings", "/admin/api/clients/none/enable"):
        assert goes_to_provider(await post_form(site, path, {"enabled": "on"}))
        assert not goes_to_provider(await post_form(site, path, {}))


async def test_the_api_that_is_on_already_asks_no_login_for_its_other_switch(site: Site) -> None:
    await site.login_as(SUPER)
    await post_form(site, "/admin/api/settings", {"enabled": "on", "docs_public": "on"})
    await site.login_through_sso(SUPER)
    await site.age_login("/admin/api")
    await site.login_through_sso(SUPER)

    saved = await post_form(site, "/admin/api/settings", {"enabled": "on"})

    assert "done=saved" in saved.headers["location"]


async def test_a_login_that_no_longer_counts_is_not_revived_by_a_higher_limit(site: Site) -> None:
    set_settings(site, admin_reauth_minutes=5)
    await site.login_as(SUPER)
    site.clock.advance(timedelta(minutes=6))
    await site.login_through_sso(SUPER)
    setting = "/admin/settings/admin_reauth_minutes"

    assert goes_to_provider(await post_form(site, setting, {"value": "60"}))
    assert goes_to_provider(await post_form(site, f"{setting}/reset", {}))
    assert goes_to_provider(await post_form(site, f"{setting}/adopt", {}))
    topic = {"admin_reauth_minutes": "45"}
    assert goes_to_provider(await post_form(site, "/admin/settings/topic/admin_session", topic))
    assert not goes_to_provider(
        await post_form(site, "/admin/settings/admin_idle_minutes", {"value": "30"})
    )


async def test_a_mapping_left_behind_is_not_saved_by_the_login_for_another_change(
    site: Site,
) -> None:
    await site.login_through_sso(SUPER)
    await post_form(site, "/admin/settings/login/test", LOGIN_FORM)
    await site.client.get("/admin/login?fresh=1")  # and the person walks away
    site.idp.trial_principal = SUPER
    site.idp.authenticated_at = site.clock.now()
    await site.client.get("/admin/login?proof=1&next=/admin/logging")

    back = await site.client.get("/admin/callback", params=CALLBACK)

    assert back.headers["location"] == "/admin/logging"
    await site.client.get("/admin/settings")
    assert site.app.state.settings.oidc_role_claim == "roles"


async def test_the_page_asks_before_the_form_is_filled_in(site: Site) -> None:
    notice = "wat u nu invult, gaat verloren"
    await site.login_through_sso(SUPER)
    page = (await site.client.get("/admin/integrations")).text
    assert notice in page
    assert 'href="/admin/login?proof=1&amp;next=/admin/integrations%23login-first"' in page

    site.idp.authenticated_at = site.clock.now()
    await site.client.get("/admin/login?proof=1&next=/admin/integrations%23login-first")
    back = await site.client.get("/admin/callback", params=CALLBACK)

    assert back.headers["location"] == "/admin/integrations#login-first"
    assert notice not in (await site.client.get("/admin/integrations")).text


async def test_the_host_can_do_without_for_a_provider_that_reports_no_login_time(
    site: Site,
) -> None:
    set_settings(site, admin_proven_login_required=False)
    await site.login_through_sso(SUPER)

    added = await post_form(site, TARGETS, TARGET)

    assert "done=alert_target_added" in added.headers["location"]
    assert (
        "wat u nu invult, gaat verloren" not in (await site.client.get("/admin/integrations")).text
    )
    await site.age_login("/admin/integrations")
    old = await post_form(site, TARGETS, TARGET)
    assert old.headers["location"].startswith("/admin/login?next=")  # still a recent login


@pytest.mark.parametrize("skipped", [True, False])
async def test_the_login_mapping_is_saved_by_a_real_login_only(site: Site, skipped: bool) -> None:
    """Going around the address of the dry run does not save the mapping on single sign-on."""
    await site.login_through_sso(SUPER)
    await post_form(site, "/admin/settings/login/test", LOGIN_FORM)
    site.idp.trial_principal = SUPER
    await site.client.get("/admin/login" if skipped else "/admin/login?fresh=1")

    await site.client.get("/admin/callback", params=CALLBACK)

    await site.client.get("/admin/settings")
    assert site.app.state.settings.oidc_role_claim == "roles"


async def test_waiting_until_the_limit_is_enough(site: Site) -> None:
    await site.login_as(SUPER)
    set_settings(site, admin_reauth_minutes=10)
    site.clock.advance(timedelta(minutes=10))
    assert (await post_form(site, TARGETS, TARGET)).status_code == 303
    site.clock.advance(timedelta(seconds=1))
    assert goes_to_provider(await post_form(site, TARGETS, TARGET))


async def test_the_api_switched_off_meanwhile_is_not_switched_on_without_a_real_login(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    await site.login_as(SUPER)
    await post_form(site, "/admin/api/settings", {"enabled": "on"})
    await site.login_through_sso(SUPER)
    await site.age_login("/admin/api")
    await site.login_through_sso(SUPER)
    service: ApiAccessService = site.app.state.api_access
    save = service.save_settings

    async def switched_off_first(*args: Any, **values: Any) -> list[str]:
        await save(SUPER, enabled=False, docs_public=False)
        return await save(*args, **values)

    monkeypatch.setattr(service, "save_settings", switched_off_first)

    assert goes_to_provider(await post_form(site, "/admin/api/settings", {"enabled": "on"}))
    assert (await service.settings()).enabled is False
