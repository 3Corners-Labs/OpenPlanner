"""The check buttons: "Koppeling controleren" on a group, and the three on Koppelingen."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.db.reports import HEALTH_REPORT, REGISTRATIONS_REPORT
from app.adapters.integrations import Integrations
from app.adapters.webhooks import sign_webex
from app.config import Settings
from app.domain.checks import CheckArea, CheckStatus, Finding
from app.domain.integration_check import SERVICE_APP_REPORT
from app.main import create_app
from tests.fakes.clock import FixedClock
from tests.fakes.identity import FakeIdentityProvider
from tests.fakes.integrations import FakeChecker, FakeVideo
from tests.fakes.tokens import ACCESS_TOKEN, REVOKED_SECRETS, revoked_tokens, webex_client
from tests.support.admin_site import (
    ORG_ADMIN,
    SAME_ORIGIN,
    SUPER,
    Site,
    audit_events,
    running_site,
)
from tests.support.app_client import served
from tests.support.domain import NOW
from tests.support.group_settings import SETTINGS, SETTINGS_FORM, save_settings
from tests.support.reports import stored_report

FINDINGS = [
    Finding(CheckArea.WEBEX, "webex.host_ok", CheckStatus.OK, (("host", "host@example.nl"),)),
    Finding(
        CheckArea.WXCC,
        "wxcc.schema.refused",
        CheckStatus.FAIL,
        (("missing", "meetingLink"), ("extra", "videoafspraak_Naam")),
    ),
    Finding(CheckArea.WXCC, "wxcc.screenpop.missing", CheckStatus.WARN),
    Finding(
        CheckArea.WEBHOOKS,
        "webhooks.delivery_failed",
        CheckStatus.FAIL,
        (("endpoint", "wxcc"), ("outcome", "proxy_error")),
    ),
    Finding(CheckArea.WEBHOOKS, "webhooks.future_code", CheckStatus.WARN),
]


@asynccontextmanager
async def _site(settings: Settings, admin_db: str, checker: FakeChecker) -> AsyncIterator[Site]:
    """The admin site with ``checker`` as the only configured integration."""
    idp = FakeIdentityProvider()
    app = create_app(
        settings.model_copy(update={"database_url": admin_db}),
        FixedClock(NOW),
        idp,
        Integrations(checker=checker),
    )
    async with served(app) as client:
        yield Site(app, client, idp, FixedClock(NOW))


@pytest.fixture
async def checked(settings: Settings, admin_db: str) -> AsyncIterator[tuple[Site, FakeChecker]]:
    checker = FakeChecker(FINDINGS)
    async with _site(settings, admin_db, checker) as site:
        yield site, checker


@pytest.fixture
async def broken(settings: Settings, admin_db: str) -> AsyncIterator[tuple[Site, FakeChecker]]:
    checker = FakeChecker([], error=RuntimeError("adapter crashed"))
    async with _site(settings, admin_db, checker) as site:
        yield site, checker


async def test_the_settings_page_offers_the_check(checked: tuple[Site, FakeChecker]) -> None:
    site, checker = checked
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(SETTINGS)).text

    assert 'action="/admin/groups/demo/check"' in page
    assert "Deze dienst is nog niet gecontroleerd." in page
    assert checker.calls == []  # opening the page checks nothing


async def test_checking_shows_translated_findings_per_area(
    checked: tuple[Site, FakeChecker],
) -> None:
    site, checker = checked
    await site.login_as(ORG_ADMIN)

    response = await site.client.post("/admin/groups/demo/check", headers=SAME_ORIGIN)

    assert response.status_code == 303
    assert response.headers["location"] == f"{SETTINGS}?done=checked#check"
    page = (await site.client.get(response.headers["location"])).text
    assert "De koppeling is gecontroleerd." in page
    assert 'Uitslag: <span class="chip chip--danger">Fout</span>' in page
    assert "Webex (videogesprek)" in page
    assert "Een proefmeeting voor host host@example.nl is gepland" in page
    assert "voeg deze velden toe (Viewable Yes, Required No): meetingLink" in page
    assert "zet Required op No bij: videoafspraak_Naam" in page
    # The finding links to the manual section that shows the whole schema (ADR 0033).
    assert (
        '<a href="/admin/help/group-settings#field-wxcc_asset_schema">Zo lost u dit op</a>' in page
    )
    assert "Geen Screen Pop" in page
    # Delivery outcomes are translated with the integrations page's labels.
    assert "Testbericht naar wxcc: " in page
    assert "proxy_error" not in page
    assert "Onbekende uitkomst (webhooks.future_code)." in page
    assert checker.calls == [("demo", ["demo"])]  # peers: the demo organisation's groups only
    assert ("sub-org", "integration.check", "failure", "fail") in [
        (a, b, str(c), d) for a, b, c, d in await audit_events(site)
    ]


async def test_english_texts(checked: tuple[Site, FakeChecker]) -> None:
    site, _ = checked
    await site.login_as(ORG_ADMIN)
    await site.client.post("/admin/groups/demo/check", headers=SAME_ORIGIN)

    page = (await site.client.get(SETTINGS, params={"lang": "en"})).text

    assert "Check integration" in page
    assert "Webex Contact Center refuses the work item" in page


async def test_cross_site_check_is_refused(checked: tuple[Site, FakeChecker]) -> None:
    site, checker = checked
    await site.login_as(ORG_ADMIN)

    response = await site.client.post(
        "/admin/groups/demo/check", headers={"sec-fetch-site": "cross-site"}
    )

    assert response.status_code == 403
    assert checker.calls == []


# --- ADR 0065 step 2: a changed host is checked at once ---------------------------------------


async def _save(site: Site, host: str) -> httpx.Response:
    return await save_settings(site, {**SETTINGS_FORM, "video_host_email": host})


async def test_saving_a_new_host_checks_the_group_and_reports_the_failure(
    checked: tuple[Site, FakeChecker],
) -> None:
    site, checker = checked
    await site.login_as(ORG_ADMIN)

    response = await _save(site, "host@example.nl")

    assert response.status_code == 303
    assert response.headers["location"] == f"{SETTINGS}?done=saved"
    assert checker.calls == [("demo", ["demo"])]
    page = (await site.client.get(SETTINGS)).text
    assert 'Uitslag: <span class="chip chip--danger">Fout</span>' in page  # the latest check
    events = [(a, b, str(c), d) for a, b, c, d in await audit_events(site)]
    assert ("system", "integration.check", "failure", "wxcc.schema.refused") in events
    # Saving the same host again, or other settings, checks nothing.
    await _save(site, "host@example.nl")
    await save_settings(site, {**SETTINGS_FORM, "video_host_email": "host@example.nl", "name": "X"})
    assert len(checker.calls) == 1


async def test_a_crashing_check_never_blocks_the_save(
    broken: tuple[Site, FakeChecker],
) -> None:
    site, checker = broken
    await site.login_as(ORG_ADMIN)

    response = await _save(site, "host@example.nl")

    assert response.status_code == 303
    assert response.headers["location"] == f"{SETTINGS}?done=saved"
    assert checker.calls == [("demo", ["demo"])]
    page = (await site.client.get(SETTINGS)).text
    assert 'value="host@example.nl"' in page
    assert "Deze dienst is nog niet gecontroleerd." in page


# --- ADR 0082 point 3: the Service App check on Koppelingen ----------------------------------


async def test_the_service_app_check_runs_from_koppelingen_and_keeps_its_verdicts(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    before = (await site.client.get("/admin/integrations")).text
    assert 'action="/admin/integrations/service-app-check"' in before
    assert "Nog niet gecontroleerd vanuit het portaal" in before

    response = await site.client.post("/admin/integrations/service-app-check", headers=SAME_ORIGIN)

    assert response.status_code == 303
    assert response.headers["location"] == "/admin/integrations?done=checked#service-app"
    page = (await site.client.get(response.headers["location"])).text
    assert "Laatst gecontroleerd op" in page
    assert "Een verplichte aanroep mislukt" in page  # no Service App in this site
    assert "<code>token refresh</code>" in page
    assert "Webex is not configured" in page
    assert ("sub-super", "integration.service_app_check", "failure", "failed") in [
        (a, b, str(c), d) for a, b, c, d in await audit_events(site)
    ]


async def test_the_service_app_check_needs_the_integrations_permission(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    response = await site.client.post("/admin/integrations/service-app-check", headers=SAME_ORIGIN)

    assert response.status_code == 403


async def test_revoked_tokens_show_a_failed_check_instead_of_an_error(
    settings: Settings, admin_db: str
) -> None:
    # Re-authorised in Control Hub: the cached token answers 401, the refresh is refused.
    tokens, http = revoked_tokens(FixedClock(NOW))
    try:
        async with running_site(
            settings, admin_db, Integrations(tokens=tokens, video=FakeVideo())
        ) as site:
            site.app.state.http = http
            await site.login_as(SUPER)

            response = await site.client.post(
                "/admin/integrations/service-app-check", headers=SAME_ORIGIN
            )

            assert response.status_code == 303
            assert response.headers["location"] == "/admin/integrations?done=checked#service-app"
            page = (await site.client.get(response.headers["location"])).text
            assert "Een verplichte aanroep mislukt" in page
            assert "generate new tokens for the Service App" in page
            assert ("sub-super", "integration.service_app_check", "failure", "failed") in [
                (a, b, str(c), d) for a, b, c, d in await audit_events(site)
            ]
    finally:
        await http.aclose()
    report = await stored_report(admin_db, SERVICE_APP_REPORT)
    assert report is not None
    assert report.body["passed"] is False
    for secret in REVOKED_SECRETS:
        assert secret not in str(report.body)
        assert secret not in page


# --- The registration check and the delivery test on Koppelingen ------------------------------

HOOKS = "https://hooks.example.nl"
WEBEX_SECRET = "w" * 32


def _webex(seen: list[httpx.Request]) -> Callable[[httpx.Request], httpx.Response]:
    """Webex with no webhooks, and our webhook address that checks the Webex signature."""

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/access_token":
            return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600})
        seen.append(request)
        if request.url.path == "/v1/webhooks":
            return httpx.Response(200, json={"items": []})
        if request.url.host != "hooks.example.nl":
            return httpx.Response(404)  # the portal's name does not serve webhooks (ADR 0124)
        signed = sign_webex(request.content, WEBEX_SECRET)["X-Spark-Signature"]
        return httpx.Response(204 if request.headers.get("X-Spark-Signature") == signed else 401)

    return route


@asynccontextmanager
async def _wired(
    settings: Settings, admin_db: str, seen: list[httpx.Request], *, secret: str | None
) -> AsyncIterator[Site]:
    """The site with a Service App on a mock Webex and the Webex webhook secret ``secret``."""
    tokens, http = webex_client(_webex(seen), FixedClock(NOW))
    configured = settings.model_copy(
        update={
            "webhook_base_url": HOOKS,
            "webex_webhook_secret": SecretStr(secret) if secret else None,
            "webex_api_base_url": "https://webexapis.example/v1",
        }
    )
    try:
        async with running_site(
            configured, admin_db, Integrations(tokens=tokens, video=FakeVideo())
        ) as site:
            site.app.state.http = http
            site.app.state.provider_http = http
            yield site
    finally:
        await http.aclose()


async def test_without_a_service_app_the_page_says_what_each_check_needs(
    site: Site, admin_db: str
) -> None:
    await site.login_as(SUPER)

    page = (await site.client.get("/admin/integrations")).text
    listed = await site.client.post("/admin/integrations/registrations-check", headers=SAME_ORIGIN)
    tested = await site.client.post("/admin/integrations/delivery-test", headers=SAME_ORIGIN)

    assert "Zo test u de koppelingen" in page
    assert 'href="#registrations"' in page
    assert "Controleren kan pas als de Service App is ingesteld" in page
    assert "Testen kan pas als WEBEX_WEBHOOK_SECRET of WXCC_WEBHOOK_SECRET" in page
    assert "Zet WXCC_WEBHOOK_SECRET in de omgeving van web en worker" in page
    assert "is geen https-adres" in page  # the test site runs on http
    assert 'action="/admin/integrations/registrations-check"' not in page
    assert 'action="/admin/integrations/delivery-test"' not in page
    assert "in de web-container" not in page
    assert listed.headers["location"] == "/admin/integrations#registrations"
    assert tested.headers["location"] == "/admin/integrations#delivery"
    assert await stored_report(admin_db, REGISTRATIONS_REPORT) is None
    assert await stored_report(admin_db, HEALTH_REPORT) is None
    actions = [action for _, action, _, _ in await audit_events(site)]
    assert "integration.registrations_check" not in actions
    assert "integration.delivery_test" not in actions


async def test_a_service_app_without_the_webex_secret_cannot_list(
    settings: Settings, admin_db: str
) -> None:
    seen: list[httpx.Request] = []
    async with _wired(settings, admin_db, seen, secret=None) as site:
        await site.login_as(SUPER)
        page = (await site.client.get("/admin/integrations")).text
        await site.client.post("/admin/integrations/registrations-check", headers=SAME_ORIGIN)

    assert "Controleren kan pas als de Service App is ingesteld" in page
    assert 'action="/admin/integrations/registrations-check"' not in page
    assert "is geen https-adres" not in page
    assert not seen
    assert await stored_report(admin_db, REGISTRATIONS_REPORT) is None


async def test_the_registrations_check_lists_at_webex_and_keeps_the_result(
    settings: Settings, admin_db: str
) -> None:
    seen: list[httpx.Request] = []
    async with _wired(settings, admin_db, seen, secret=WEBEX_SECRET) as site:
        await site.login_as(SUPER)
        before = (await site.client.get("/admin/integrations")).text
        response = await site.client.post(
            "/admin/integrations/registrations-check", headers=SAME_ORIGIN
        )
        page = (await site.client.get(response.headers["location"])).text
        events = await audit_events(site)

    assert 'action="/admin/integrations/registrations-check"' in before
    assert response.headers["location"] == "/admin/integrations?done=checked#registrations"
    assert [(r.method, r.url.path) for r in seen] == [("GET", "/v1/webhooks")]
    assert await stored_report(admin_db, REGISTRATIONS_REPORT) is not None
    assert f"vergeleken met {HOOKS}" in page
    assert ("sub-super", "integration.registrations_check") in [(a, b) for a, b, _, _ in events]


async def test_the_delivery_test_posts_to_the_own_address_and_keeps_the_outcomes(
    settings: Settings, admin_db: str
) -> None:
    seen: list[httpx.Request] = []
    async with _wired(settings, admin_db, seen, secret=WEBEX_SECRET) as site:
        await site.login_as(SUPER)
        response = await site.client.post("/admin/integrations/delivery-test", headers=SAME_ORIGIN)
        page = (await site.client.get(response.headers["location"])).text
        events = await audit_events(site)

    assert response.headers["location"] == "/admin/integrations?done=checked#delivery"
    posted = [r for r in seen if r.method == "POST"]
    # Both events to the webhook host; the portal's name, which is another one, is asked as well.
    assert [str(r.url) for r in posted] == [
        f"{HOOKS}/webhooks/webex",
        f"{HOOKS}/webhooks/webex",
        f"{settings.public_base_url.rstrip('/')}/webhooks/webex",
    ]
    assert not any("authorization" in r.headers for r in posted)
    assert await stored_report(admin_db, HEALTH_REPORT) is not None
    assert "<code>/webhooks/webex</code>" in page
    assert f"<code>{settings.public_base_url.rstrip('/')}/webhooks/webex</code>" in page
    assert ("sub-super", "integration.delivery_test", "success", "passed") in [
        (a, b, str(c), d) for a, b, c, d in events
    ]


@pytest.mark.parametrize(
    "path", ["/admin/integrations/registrations-check", "/admin/integrations/delivery-test"]
)
async def test_the_webhook_checks_need_the_integrations_permission(site: Site, path: str) -> None:
    await site.login_as(ORG_ADMIN)

    response = await site.client.post(path, headers=SAME_ORIGIN)

    assert response.status_code == 403
