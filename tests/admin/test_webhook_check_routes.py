"""*Registraties controleren* and *Aflevering testen* on *Koppelingen*.

The buttons run the code of ``webhooks-list`` and ``webhooks-health``, keep the result for the
page and audit the run; without what a check needs the page says what is missing.
"""

from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.db.engine import create_engine
from app.adapters.db.reports import HEALTH_REPORT, REGISTRATIONS_REPORT, ReportStore
from app.adapters.integrations import Integrations
from app.config import Settings
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeVideo
from tests.fakes.tokens import ACCESS_TOKEN, webex_client
from tests.support.admin_site import ORG_ADMIN, SAME_ORIGIN, SUPER, Site, audit_events, running_site
from tests.support.domain import NOW

BASE = "https://hooks.example.nl"


async def _stored(admin_db: str, name: str) -> bool:
    """Whether a report ``name`` is stored."""
    engine = create_engine(admin_db)
    try:
        return await ReportStore(engine).get(name) is not None
    finally:
        await engine.dispose()


@pytest.fixture
def seen() -> list[httpx.Request]:
    """The requests that left for Webex or the webhook address."""
    return []


@pytest.fixture
async def wired(
    settings: Settings, admin_db: str, seen: list[httpx.Request]
) -> AsyncIterator[Site]:
    """The site with a Service App on a mock Webex and a Webex webhook secret."""

    def webex(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/access_token":
            return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600})
        seen.append(request)
        if request.url.path == "/v1/webhooks":
            return httpx.Response(200, json={"items": []})
        return httpx.Response(401)  # the webhook address refuses: wrong secret on this mock

    tokens, http = webex_client(webex, FixedClock(NOW))
    configured = settings.model_copy(
        update={
            "webhook_base_url": BASE,
            "webex_webhook_secret": SecretStr("w" * 32),
            "webex_api_base_url": "https://webexapis.example/v1",
        }
    )
    async with running_site(
        configured, admin_db, Integrations(tokens=tokens, video=FakeVideo())
    ) as site:
        site.app.state.http = http
        yield site
    await http.aclose()


async def test_without_a_service_app_the_page_says_what_each_check_needs(
    site: Site, admin_db: str
) -> None:
    await site.login_as(SUPER)

    page = (await site.client.get("/admin/integrations")).text
    response = await site.client.post(
        "/admin/integrations/registrations-check", headers=SAME_ORIGIN
    )

    assert "Zo test u de koppelingen" in page
    assert 'href="#registrations"' in page
    assert "Controleren kan pas als de Service App is ingesteld" in page
    assert "Testen kan pas als WEBEX_WEBHOOK_SECRET of WXCC_WEBHOOK_SECRET" in page
    assert "Zet WXCC_WEBHOOK_SECRET in de omgeving van web en worker" in page
    assert 'action="/admin/integrations/registrations-check"' not in page
    assert "in de web-container" not in page
    assert response.headers["location"] == "/admin/integrations?done=checked#registrations"
    assert not await _stored(admin_db, REGISTRATIONS_REPORT)


async def test_the_registrations_check_lists_at_webex_and_keeps_the_result(
    wired: Site, admin_db: str, seen: list[httpx.Request]
) -> None:
    await wired.login_as(SUPER)
    before = (await wired.client.get("/admin/integrations")).text
    assert 'action="/admin/integrations/registrations-check"' in before

    response = await wired.client.post(
        "/admin/integrations/registrations-check", headers=SAME_ORIGIN
    )

    assert response.headers["location"] == "/admin/integrations?done=checked#registrations"
    assert [(r.method, r.url.path) for r in seen] == [("GET", "/v1/webhooks")]
    assert await _stored(admin_db, REGISTRATIONS_REPORT)
    page = (await wired.client.get(response.headers["location"])).text
    assert f"vergeleken met {BASE}" in page
    assert ("sub-super", "integration.registrations_check") in [
        (actor, action) for actor, action, _, _ in await audit_events(wired)
    ]


async def test_the_delivery_test_posts_to_the_own_address_and_keeps_the_outcomes(
    wired: Site, admin_db: str, seen: list[httpx.Request]
) -> None:
    await wired.login_as(SUPER)

    response = await wired.client.post("/admin/integrations/delivery-test", headers=SAME_ORIGIN)

    assert response.headers["location"] == "/admin/integrations?done=checked#delivery"
    posted = [r for r in seen if r.method == "POST"]
    assert [str(r.url) for r in posted] == [f"{BASE}/webhooks/webex"] * 2
    assert not any("authorization" in r.headers for r in posted)
    assert await _stored(admin_db, HEALTH_REPORT)
    page = (await wired.client.get(response.headers["location"])).text
    assert "<code>/webhooks/webex</code>" in page
    assert ("sub-super", "integration.delivery_test", "failure", "failed") in [
        (a, b, str(c), d) for a, b, c, d in await audit_events(wired)
    ]


@pytest.mark.parametrize(
    "path", ["/admin/integrations/registrations-check", "/admin/integrations/delivery-test"]
)
async def test_the_webhook_checks_need_the_integrations_permission(site: Site, path: str) -> None:
    await site.login_as(ORG_ADMIN)

    response = await site.client.post(path, headers=SAME_ORIGIN)

    assert response.status_code == 403
