from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.audit import Outcome
from app.domain.authorization import LOCKED_PERMISSIONS, PII_PERMISSIONS
from tests.support.admin_site import (
    GROUP_ADMIN,
    NO_ROLE,
    ORG_ADMIN,
    OUTSIDER,
    SAME_ORIGIN,
    SUPER,
    Site,
    audit_events,
    goes_to_provider,
)
from tests.support.app_client import app_client
from tests.support.principals import legacy_claims


async def _sign_in_with_next(site: Site, next_url: str) -> str:
    """Start a login with ``next_url``, complete it, and return where the callback sends."""
    await site.client.get("/admin/login", params={"next": next_url})
    site.idp.next_principal = GROUP_ADMIN
    response = await site.client.get("/admin/callback", params={"code": "c", "state": "state-1"})
    return response.headers["location"]


async def _login_through(site: Site, page: str) -> tuple[str, str]:
    """Open ``page`` without a session, sign in, and return (login location, final location)."""
    sent = await site.client.get(page)
    assert sent.status_code == 303
    login = sent.headers["location"]
    await site.client.get(login)
    site.idp.next_principal = SUPER
    back = await site.client.get("/admin/callback", params={"code": "c", "state": "state-1"})
    return login, back.headers["location"]


async def test_login_redirects_to_the_identity_provider(site: Site) -> None:
    response = await site.client.get("/admin/login", params={"next": "/admin/rights"})

    assert goes_to_provider(response)
    assert site.idp.redirect_uris == ["http://127.0.0.1:8000/admin/callback"]
    cookie = response.headers["set-cookie"].lower()
    assert "op_admin=" in cookie
    assert "path=/admin" in cookie
    assert "httponly" in cookie
    assert "samesite=lax" in cookie


@pytest.mark.parametrize("method", ["POST", "GET"])
async def test_a_form_sent_with_an_expired_login_reaches_the_provider(
    site: Site, method: str
) -> None:
    """Browsers block a redirect after a form that leaves the site (CSP ``form-action``)."""
    page = "/admin/groups/demo/settings"
    await site.login_as(GROUP_ADMIN)
    site.clock.advance(timedelta(hours=12))

    hop = await site.client.request(method, page, headers=SAME_ORIGIN)
    for _ in range(3):
        if hop.status_code != 303:
            break
        assert hop.headers["location"].startswith("/admin/")
        hop = await site.client.get(hop.headers["location"])

    assert goes_to_provider(hop)


async def test_successful_login_starts_a_fresh_session_and_is_audited(site: Site) -> None:
    await site.client.get("/admin/login", params={"next": "/admin/rights"})
    before = site.client.cookies.get("op_admin")
    site.idp.next_principal = GROUP_ADMIN

    response = await site.client.get("/admin/callback", params={"code": "c", "state": "state-1"})

    assert response.status_code == 303
    assert response.headers["location"] == "/admin/rights"
    assert site.client.cookies.get("op_admin") != before  # no session fixation
    assert ("sub-group", "admin.login", Outcome.SUCCESS, "group_admin") in await audit_events(site)


@pytest.mark.parametrize(
    "params", [{"code": "c", "state": "forged"}, {"code": "c"}, {"state": "state-1"}]
)
async def test_bad_state_or_missing_code_fails(site: Site, params: dict[str, str]) -> None:
    await site.client.get("/admin/login")

    response = await site.client.get("/admin/callback", params=params)

    assert response.status_code == 400
    assert "Inloggen mislukt" in response.text
    assert ("anonymous", "admin.login", Outcome.DENIED, "invalid_state") in await audit_events(site)


async def test_callback_without_login_in_progress_fails(site: Site) -> None:
    response = await site.client.get("/admin/callback", params={"code": "c", "state": "state-1"})

    assert response.status_code == 400


async def test_a_login_can_be_completed_only_once(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)

    replay = await site.client.get("/admin/callback", params={"code": "c", "state": "state-1"})

    assert replay.status_code == 400


async def test_identity_errors_are_audited(site: Site) -> None:
    await site.client.get("/admin/login")
    site.idp.fail = "invalid_token"

    response = await site.client.get("/admin/callback", params={"code": "c", "state": "state-1"})

    assert response.status_code == 401
    assert ("anonymous", "admin.login", Outcome.DENIED, "invalid_token") in await audit_events(site)


async def test_a_login_without_a_second_factor_is_refused_with_a_clear_text(site: Site) -> None:
    await site.client.get("/admin/login")
    site.idp.fail = "mfa_required"

    response = await site.client.get("/admin/callback", params={"code": "c", "state": "state-1"})

    assert response.status_code == 401
    assert "tweede factor" in response.text
    assert ("anonymous", "admin.login", Outcome.DENIED, "mfa_required") in await audit_events(site)


async def test_a_login_without_a_second_factor_under_record_goes_on_and_is_recorded(
    site: Site,
) -> None:
    response = await site.login_with(replace(legacy_claims(GROUP_ADMIN), mfa_missing=True))

    assert response.status_code == 303  # signed in
    events = await audit_events(site)
    assert ("sub-group", "admin.login.mfa_missing", Outcome.DENIED, "mfa_missing") in events
    assert not any("Gina" in str(e) for e in events)


@pytest.mark.parametrize(
    ("next_url", "expected"),
    [
        ("https://evil.example/", "/admin/"),
        ("//evil.example/admin", "/admin/"),
        ("/g/demo", "/admin/"),
        ("/admin\\@evil", "/admin/"),
        ("javascript:x", "/admin/"),
        # A query does not loosen the guard: it is checked on the whole value first.
        ("/admin/x?y=https://evil.example/", "/admin/"),
        ("/admin/x?y=\\evil", "/admin/"),
        ("//evil.example/admin?view=queue", "/admin/"),
        ("/admin?//evil.example", "/admin"),
    ],
)
async def test_next_cannot_leave_the_admin_portal(site: Site, next_url: str, expected: str) -> None:
    landed = await _sign_in_with_next(site, next_url)

    assert landed == expected


async def test_session_has_an_absolute_lifetime(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    assert (await site.client.get("/admin/")).status_code == 200

    site.clock.advance(timedelta(hours=8, minutes=1))

    assert (await site.client.get("/admin/")).status_code == 303


async def test_tampered_cookie_means_logged_out(site: Site) -> None:
    await site.login_as(SUPER)
    site.client.cookies.set(
        "op_admin", "tampered" + (site.client.cookies.get("op_admin") or ""), path="/admin"
    )

    assert (await site.client.get("/admin/")).status_code == 303


async def test_logout(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    refused = await site.client.post("/admin/logout", headers={"sec-fetch-site": "cross-site"})
    response = await site.client.post("/admin/logout", headers=SAME_ORIGIN)

    assert refused.status_code == 403
    # Also ends the session at the provider, so single sign-on cannot log the admin back in.
    # A page navigates on, because CSP form-action 'self' blocks a cross-origin POST redirect.
    provider_logout = (
        "https://idp.test/logout?post_logout_redirect_uri=http://127.0.0.1:8000/admin/logged-out"
    )
    assert response.status_code == 200
    assert f'<meta http-equiv="refresh" content="0;url={provider_logout}">' in response.text
    assert f'href="{provider_logout}"' in response.text
    assert "form-action 'self'" in response.headers["content-security-policy"]
    assert (await site.client.get("/admin/logged-out")).status_code == 200
    assert (await site.client.get("/admin/")).status_code == 303
    assert ("sub-org", "admin.logout", Outcome.SUCCESS, "org_admin") in await audit_events(site)


async def test_a_post_without_fetch_metadata_and_without_origin_is_let_through(
    site: Site,
) -> None:
    # Intended behaviour (docs/threat-model.md, "Browser model", layer 2): a request that
    # carries neither ``Sec-Fetch-Site`` nor ``Origin`` is not a browser form post (every
    # browser that can use the portal sends one of them), so the check lets it through. What
    # keeps a cross-site page from sending it with the admin's cookie is ``SameSite=Lax``
    # (layer 1), which a test client cannot show; the other two layers are shown here.
    await site.login_as(ORG_ADMIN)

    foreign_origin = await site.client.post(
        "/admin/logout", headers={"origin": "https://evil.test"}
    )
    bare = await site.client.post("/admin/logout")

    assert foreign_origin.status_code == 403
    assert bare.status_code == 200
    assert (await site.client.get("/admin/")).status_code == 303


async def test_audit_log_shows_names_and_logins_within_the_organisation(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    await site.login_as(OUTSIDER)
    await site.login_as(ORG_ADMIN)

    text = (await site.client.get("/admin/audit")).text

    assert "<td>Gina Group</td>" in text  # name, not the subject identifier
    assert "sub-group" not in text
    assert "Otto Other" not in text  # logged in to another organisation


async def test_audit_log_names_failed_logins_as_not_signed_in(site: Site) -> None:
    await site.client.get("/admin/callback", params={"code": "c", "state": "forged"})
    await site.login_as(SUPER)

    assert "<td>Niet ingelogd</td>" in (await site.client.get("/admin/audit")).text


async def test_denials_are_audited(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)

    await site.client.get("/admin/groups/andere-team")
    await site.client.get("/admin/organisations")

    events = await audit_events(site)
    assert ("sub-group", "group.view", Outcome.DENIED, "out_of_scope") in events
    assert ("sub-group", "organisation.view", Outcome.DENIED, "out_of_scope") in events


async def test_dashboard_lists_only_groups_in_scope(site: Site) -> None:
    expected = {
        SUPER: {"demo", "andere-team"},
        ORG_ADMIN: {"demo"},
        GROUP_ADMIN: {"demo"},
        OUTSIDER: {"andere-team"},
    }
    for principal, groups in expected.items():
        await site.login_as(principal)
        text = (await site.client.get("/admin/")).text
        assert {g for g in ("demo", "andere-team") if f'href="/admin/groups/{g}"' in text} == groups


async def test_navigation_follows_the_matrix(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    group_admin_page = (await site.client.get("/admin/")).text
    await site.login_as(ORG_ADMIN)
    org_admin_page = (await site.client.get("/admin/")).text

    assert 'href="/admin/audit"' in group_admin_page  # ADR 0031: the own groups' log
    assert 'href="/admin/audit"' in org_admin_page
    assert 'href="/admin/integrations"' not in group_admin_page
    assert 'href="/admin/integrations"' not in org_admin_page
    assert 'href="/admin/rights"' in group_admin_page
    assert 'aria-current="page"' in group_admin_page
    assert '<p class="admin-profile__who">Gina Group</p>' in group_admin_page


async def test_rights_page_shows_scope_per_permission(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    text = (await site.client.get("/admin/rights")).text

    assert "Dienstbeheerder" in text
    assert "Bezetting en afwijkende bezetting beheren" in text
    assert "Diensten: demo" in text
    assert "Dienstinstellingen wijzigen" not in text


async def test_group_page_lists_the_admins_rights_for_that_group(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    text = (await site.client.get("/admin/groups/demo")).text

    assert "Demo: videogesprek" in text
    assert "5 minuten voor de start" in text
    assert "Bezetting en afwijkende bezetting beheren" in text
    assert "Dienstinstellingen wijzigen" not in text


async def test_audit_log_is_scoped_and_translated(site: Site) -> None:
    await site.login_as(OUTSIDER)
    await site.client.get("/admin/groups/demo")  # denied: about organisation demo
    await site.login_as(ORG_ADMIN)

    text = (await site.client.get("/admin/audit")).text

    assert "Geweigerd" in text
    assert "demo / demo" in text
    assert "andere" not in text.split("<tbody>")[1] if "<tbody>" in text else True


async def test_matrix_page(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    text = (await site.client.get("/admin/matrix")).text

    assert "Koppelingen en geheimen beheren" in text
    assert "Deelnemers (zonder inloggen)" in text
    # ADR 0069: moving and cancelling each have their own deadline.
    assert "Met de beheerlink, tot het aantal minuten voor de start dat de dienst instelt" in text
    assert "Met de beheerlink, tot de start<" in text


async def test_matrix_page_marks_the_bounds_and_shows_the_auditor(site: Site) -> None:
    # ADR 0039: locked and personal-data permissions are marked in words, not by colour.
    await site.login_as(GROUP_ADMIN)
    text = (await site.client.get("/admin/matrix")).text

    assert "Compliance en privacy (alleen lezen)" in text
    assert text.count("Alleen superuser</span>") == len(LOCKED_PERMISSIONS)
    assert text.count("Persoonsgegevens</span>") == len(PII_PERMISSIONS)  # incl. bookings.manage
    assert "rechtstreeks uit de code" not in text


async def test_no_role_sees_a_forbidden_page(site: Site) -> None:
    await site.login_as(NO_ROLE)
    response = await site.client.get("/admin/")

    assert response.status_code == 403
    assert "Geen toegang" in response.text
    assert "geen rol in het beheerportaal" in response.text
    assert 'href="/admin/">' not in response.text  # the overview would only loop back here


async def test_forbidden_page_keeps_the_admin_menu_and_logout(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get("/admin/groups/andere-team")).text

    assert "<title>Geen toegang – Beheer</title>" in text
    assert 'href="/admin/rights"' in text
    assert 'action="/admin/logout"' in text
    assert 'href="/admin/">Terug naar het overzicht' in text


async def test_public_admin_pages_say_beheer(site: Site) -> None:
    text = (await site.client.get("/admin/logged-out")).text

    assert '<span class="admin-brand">' in text
    assert "<span>Beheer</span>" in text
    assert 'action="/admin/logout"' not in text


async def test_unknown_group_is_a_404(site: Site) -> None:
    await site.login_as(SUPER)

    assert (await site.client.get("/admin/groups/nope")).status_code == 404


async def test_admin_login_disabled_without_identity_provider(settings) -> None:  # type: ignore[no-untyped-def]
    async with app_client(settings) as client:
        response = await client.get("/admin/login")

    assert response.status_code == 503
    assert "Beheer niet beschikbaar" in response.text


async def test_the_query_of_the_page_survives_the_login(site: Site) -> None:
    _, landed = await _login_through(site, "/admin/groups/demo/usage?view=queue&from=2026-11-01")

    assert landed == "/admin/groups/demo/usage?view=queue&from=2026-11-01"


async def test_a_next_with_a_query_survives_the_login(site: Site) -> None:
    landed = await _sign_in_with_next(site, "/admin/groups/demo/usage?view=queue")

    assert landed == "/admin/groups/demo/usage?view=queue"


@pytest.mark.parametrize(
    ("page", "kept"),
    [
        # A token, code or state never goes into the login URL or the session (ADR 0011).
        ("/admin/alerts/close?token=0123456789abcdef&next=/admin/", "/admin/alerts/close"),
        ("/admin/groups/demo/usage?view=queue&code=abc", "/admin/groups/demo/usage?view=queue"),
        # Free text (a search, an address) is not carried: no personal data into a URL.
        ("/admin/staff?q=jan%40voorbeeld.nl&view=all", "/admin/staff?view=all"),
        ("/admin/staff?q=Jan+Jansen", "/admin/staff"),
        ("/admin/staff?q=jansen&view=all", "/admin/staff?view=all"),
        # A confirmation is shown once, never again after the login.
        ("/admin/groups/demo?done=saved&count=3", "/admin/groups/demo"),
        # A value that names another site stays a query value under /admin, never a target.
        ("/admin/groups/demo?next=https://evil.example/", "/admin/groups/demo"),
    ],
)
async def test_the_kept_query_holds_no_token_and_no_free_text(
    site: Site, page: str, kept: str
) -> None:
    login, landed = await _login_through(site, page)

    assert landed == kept
    for secret in ("0123456789abcdef", "abc", "voorbeeld", "ansen", "evil", "saved"):
        if secret not in kept:
            assert secret not in login
            assert secret not in landed


async def test_a_long_query_is_dropped_whole(site: Site) -> None:
    query = "&".join(f"p{i}=v" for i in range(20))

    _, landed = await _login_through(site, f"/admin/groups/demo/usage?{query}")

    assert landed == "/admin/groups/demo/usage"


@pytest.mark.parametrize(
    ("next_url", "kept"),
    [
        ("/admin/#widget-alerts", "/admin/#widget-alerts"),
        ("/admin/x?view=queue#widget-tasks", "/admin/x?view=queue#widget-tasks"),
        ("/admin/x#<script>", "/admin/x"),
        ("/admin/x?q=Jan+Jansen#top", "/admin/x#top"),
    ],
)
async def test_a_plain_anchor_comes_back_and_nothing_else(
    site: Site, next_url: str, kept: str
) -> None:
    assert await _sign_in_with_next(site, next_url) == kept
