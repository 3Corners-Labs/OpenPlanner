"""An organisation's own Meetings webhooks at its own Webex organisation (ADR 0131 point 8, 11)."""

import hashlib
import hmac
import json
from datetime import datetime
from typing import Any

import httpx

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.organisation_dispatch import OrganisationWxcc
from app.adapters.webex_connections import SealedWebexConnections
from app.adapters.webex_webhooks import OrganisationWebexWebhooks
from app.domain.contact_center import Registration
from app.domain.webex_connection import WebexConnectionChange
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeReports, FakeSecrets
from tests.support.domain import NOW

WEBEX = "https://webexapis.com/v1"
BASE = "https://op.voorbeeld.nl"
OWN = f"{BASE}/webhooks/webex/demo"
INSTALLATION = f"{BASE}/webhooks/webex"
OTHER = f"{BASE}/webhooks/webex/andere"
HOST = "host@voorbeeld.nl"


class _Reports:
    """The report store's ``put``, remembered by name."""

    def __init__(self) -> None:
        self.kept: dict[str, dict[str, object]] = {}

    async def put(self, name: str, body: dict[str, object], now: datetime) -> None:
        self.kept[name] = body


class _Webex:
    """A Webex organisation that holds webhooks and the public address that answers tests."""

    def __init__(self, hooks: list[dict[str, Any]] | None = None) -> None:
        self.hooks = hooks or []
        self.secret = ""
        """The webhook secret the public address verifies with."""
        self.calls: list[tuple[str, str]] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._answer)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        url, method = str(request.url).split("?")[0], request.method
        self.calls.append((method, url))
        if url.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": "own-access", "expires_in": 3600})
        if url.startswith(BASE):  # the public address: a verified event is accepted
            signature = hmac.new(self.secret.encode(), request.content, hashlib.sha1).hexdigest()
            return httpx.Response(
                204 if request.headers.get("x-spark-signature") == signature else 401
            )
        if url == f"{WEBEX}/webhooks" and method == "GET":
            return httpx.Response(200, json={"items": self.hooks})
        if url == f"{WEBEX}/webhooks" and method == "POST":
            body = json.loads(request.content)
            self.hooks.append({"id": f"new{len(self.hooks)}", **body})
            return httpx.Response(200, json={"id": "new"})
        return httpx.Response(204)  # PUT and DELETE


def _hook(identifier: str, target: str, event: str = "started", host: str | None = HOST) -> dict:
    return {
        "id": identifier,
        "resource": "meetings",
        "event": event,
        "targetUrl": target,
        "filter": f"hostEmail={host}" if host else "",
    }


async def _adapter(
    webex: _Webex, *, connected: bool = True, secret: bool = True
) -> tuple[OrganisationWebexWebhooks, SealedWebexConnections, _Reports]:
    secrets = FakeSecrets()
    http = httpx.AsyncClient(transport=webex.transport())
    sealed = SealedWebexConnections(secrets, FakeReports())  # type: ignore[arg-type]
    contact_centers = SealedConnections(secrets)
    organisations = OrganisationWxcc(
        contact_centers, secrets, http, FixedClock(NOW), WEBEX, webhook_base=BASE, webex=sealed
    )
    if connected:
        await sealed.save(1, WebexConnectionChange("client", None, "secret", "refresh"), NOW)
    if connected and not secret:
        secrets.values["webex:1"].pop("webhook_secret", None)
    reports = _Reports()
    secrets_of = await sealed.webhook_secrets(1) if connected else None
    webex.secret = secrets_of.current if secrets_of else ""

    async def slug_of(organisation_id: int) -> str | None:
        return "demo" if organisation_id == 1 else None

    adapter = OrganisationWebexWebhooks(
        organisations,
        sealed,
        contact_centers,
        http,
        reports,  # type: ignore[arg-type]
        BASE,
        slug_of=slug_of,
    )
    return adapter, sealed, reports


async def test_registering_creates_the_missing_webhooks_at_its_own_address_per_host() -> None:
    webex = _Webex()
    adapter, sealed, _ = await _adapter(webex)

    outcome = await adapter.register(1, "demo", [HOST])

    assert outcome is Registration.REGISTERED
    assert len(webex.hooks) == 4  # started, ended, joined, left
    assert {hook["targetUrl"] for hook in webex.hooks} == {OWN}
    secrets = await sealed.webhook_secrets(1)
    assert secrets is not None
    assert {hook["secret"] for hook in webex.hooks} == {secrets.current}
    assert not [call for call in webex.calls if call[0] == "DELETE"]


async def test_a_rotation_updates_the_existing_webhooks_in_place() -> None:
    webex = _Webex()
    adapter, _, _ = await _adapter(webex)
    await adapter.register(1, "demo", [HOST])
    webex.calls.clear()

    outcome = await adapter.register(1, "demo", [HOST])

    assert outcome is Registration.REGISTERED
    assert [call[0] for call in webex.calls if "/webhooks" in call[1]].count("PUT") == 4
    assert not [call for call in webex.calls if call[0] in ("POST", "DELETE")]


async def test_nothing_is_registered_without_a_connection_or_a_secret() -> None:
    webex = _Webex()
    bare, _, _ = await _adapter(webex, connected=False)
    no_secret, _, _ = await _adapter(webex, secret=False)

    assert await bare.register(1, "demo", [HOST]) is Registration.NOT_READY
    assert await no_secret.register(1, "demo", [HOST]) is (Registration.NOT_READY)
    assert await bare.check(1, "demo", [HOST], NOW) is None
    assert await bare.test(1, "demo", NOW) is None
    assert await bare.probe(1, HOST, NOW) is None
    assert await bare.reset(1, "demo", [HOST], NOW, confirmed=True) is None
    assert webex.hooks == []


async def test_the_check_shows_only_the_organisations_own_addresses_as_its_own() -> None:
    webex = _Webex(
        [
            _hook("own1", OWN),
            _hook("inst1", INSTALLATION),
            _hook("other1", OTHER),
        ]
    )
    adapter, _, reports = await _adapter(webex)

    listing = await adapter.check(1, "demo", [HOST], NOW)

    assert listing is not None
    assert not listing.stale  # the installation's and another organisation's are foreign
    assert [r.target for r in listing.registrations if r.state.value == "current"] == [OWN]
    assert "webhook_registrations:1" in reports.kept


async def test_resetting_deletes_only_the_organisations_own_stale_webhooks() -> None:
    webex = _Webex(
        [
            _hook("own-stale", OWN, host=None),  # no hostEmail filter: every meeting
            _hook("own-ok", OWN),
            _hook("inst-stale", INSTALLATION, host=None),
            _hook("other-stale", OTHER, host=None),
        ]
    )
    adapter, _, _ = await _adapter(webex)

    dry = await adapter.reset(1, "demo", [HOST], NOW, confirmed=False)
    assert dry is not None
    assert not [call for call in webex.calls if call[0] == "DELETE"]
    assert any("own-stale" in line for line in dry)

    done = await adapter.reset(1, "demo", [HOST], NOW, confirmed=True)

    assert done is not None
    deleted = [call[1] for call in webex.calls if call[0] == "DELETE"]
    assert deleted == [f"{WEBEX}/webhooks/own-stale"]


async def test_the_delivery_test_goes_to_the_organisations_own_address_and_is_kept() -> None:
    webex = _Webex()
    adapter, _, reports = await _adapter(webex)

    deliveries = await adapter.test(1, "demo", NOW)

    assert deliveries is not None
    assert all(d.ok for d in deliveries)
    sent = {call[1] for call in webex.calls if call[1].startswith(BASE)}
    assert sent == {OWN}
    assert "webhook_health:1" in reports.kept


async def test_the_group_check_probe_lists_one_host_and_keeps_no_report() -> None:
    webex = _Webex([_hook("own1", OWN), _hook("own2", OWN, "ended")])
    adapter, _, reports = await _adapter(webex)

    probe = await adapter.probe(1, HOST, NOW)

    assert probe is not None
    assert probe.https
    assert probe.base == BASE
    assert all(d.ok for d in probe.deliveries)
    assert len(probe.listing.missing) == 2  # joined and left are not registered
    assert reports.kept == {}
    assert await adapter.probe(2, HOST, NOW) is None  # an organisation that does not exist
