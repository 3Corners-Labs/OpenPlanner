"""An organisation's own webhooks at its platforms (ADR 0131 points 7, 8 and 11)."""

import json

import httpx
import pytest
from structlog.testing import capture_logs

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.organisation_dispatch import OrganisationWxcc
from app.adapters.organisation_webhooks import OrganisationWebhooks
from app.adapters.webex_connections import SealedWebexConnections
from app.domain.contact_center import ConnectionChange, ContactCenterKind, Registration
from app.domain.webex_connection import WebexConnectionChange
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeReports, FakeSecrets
from tests.support.domain import NOW

WEBEX = "https://webexapis.com/v1"
BASE = "https://op.voorbeeld.nl"
HOST = "host@voorbeeld.nl"
CHANGE = WebexConnectionChange("client", client_secret="client-secret", refresh_token="refresh")


class Webex:
    """A mock Webex: hands out a token, lists ``existing`` and takes every create and update."""

    def __init__(self, existing: list[dict[str, object]] | None = None, status: int = 200) -> None:
        self.existing = existing or []
        self.status = status
        self.seen: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if request.url.path.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": "org-token", "expires_in": 3600})
        if request.method == "GET":
            return httpx.Response(200, json={"items": self.existing})
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "Refused."})
        return httpx.Response(200, json={"id": "Y2-new"})

    @property
    def written(self) -> list[httpx.Request]:
        return [
            r
            for r in self.seen
            if r.method in ("POST", "PUT") and not r.url.path.endswith("/access_token")
        ]


async def _webhooks(
    webex: Webex, *, base: str = BASE, connected: bool = True, contact_center: bool = False
) -> tuple[OrganisationWebhooks, SealedWebexConnections]:
    secrets = FakeSecrets()
    http = httpx.AsyncClient(transport=httpx.MockTransport(webex))
    connections = SealedConnections(secrets)
    own = SealedWebexConnections(secrets, FakeReports())
    if connected:
        await own.save(1, CHANGE, NOW)
    if contact_center:
        await connections.save(
            1,
            ConnectionChange(
                ContactCenterKind.WEBEX_CC, "https://api.wxcc-eu2.cisco.com", "cc", "s", "r"
            ),
            NOW,
        )
    sign_in = OrganisationWxcc(connections, secrets, http, FixedClock(NOW), WEBEX, webex=own)
    return OrganisationWebhooks(sign_in, own, connections, http, base), own


async def test_each_host_gets_its_webhooks_at_the_organisations_own_address() -> None:
    webex = Webex()
    webhooks, own = await _webhooks(webex)

    outcome = await webhooks.register_meetings(1, "demo", [HOST])

    secrets = await own.webhook_secrets(1)
    assert secrets is not None
    assert outcome is Registration.REGISTERED
    assert webex.written
    for request in webex.written:
        sent = json.loads(request.content)
        assert sent["targetUrl"] == f"{BASE}/webhooks/webex/demo"
        assert sent["secret"] == secrets.current
        assert sent["filter"] == f"hostEmail={HOST}"
        assert request.headers["authorization"] == "Bearer org-token"
    assert not [r for r in webex.seen if r.method == "DELETE"]


async def test_a_refusal_of_the_platform_is_reported() -> None:
    webhooks, _ = await _webhooks(Webex(status=403))

    outcome = await webhooks.register_meetings(1, "demo", [HOST])

    assert outcome is Registration.REFUSED


@pytest.mark.parametrize(
    ("connected", "hosts", "base"),
    [(False, [HOST], BASE), (True, [], BASE)],
)
async def test_without_a_connection_or_a_host_nothing_is_registered(
    connected: bool, hosts: list[str], base: str
) -> None:
    webex = Webex()
    webhooks, _ = await _webhooks(webex, base=base, connected=connected)

    outcome = await webhooks.register_meetings(1, "demo", hosts)

    assert outcome is Registration.NOT_READY
    assert webex.written == []


async def test_a_plain_http_base_is_refused_before_any_call() -> None:
    webex = Webex()
    webhooks, _ = await _webhooks(webex, base="http://op.voorbeeld.nl")

    outcome = await webhooks.register_meetings(1, "demo", [HOST])

    assert outcome is Registration.REFUSED
    assert webex.written == []


async def test_the_side_has_its_own_paths_secrets_and_clients() -> None:
    webhooks, own = await _webhooks(Webex(), contact_center=True)

    side = await webhooks.side(1, "demo")

    secrets = await own.webhook_secrets(1)
    assert side is not None
    assert secrets is not None
    assert side.webex is not None
    assert side.wxcc is not None
    assert side.targets.webex_target == f"{BASE}/webhooks/webex/demo"
    assert side.targets.wxcc_address == f"{BASE}/webhooks/contact-center/webex_cc/demo"
    assert side.targets.webex_secret == secrets.current
    assert side.targets.wxcc_secret is not None


async def test_an_organisation_without_connections_has_no_side() -> None:
    webhooks, _ = await _webhooks(Webex(), connected=False)

    assert await webhooks.side(1, "demo") is None


async def test_registering_gives_the_existing_webhooks_the_current_secret_in_place() -> None:
    existing = {
        "id": "Y2-started",
        "name": "OpenPlanner meetings started",
        "targetUrl": f"{BASE}/webhooks/webex/demo",
        "resource": "meetings",
        "event": "started",
        "filter": f"hostEmail={HOST}",
        "status": "active",
    }
    webex = Webex([existing])
    webhooks, own = await _webhooks(webex)

    outcome = await webhooks.register_meetings(1, "demo", [HOST])

    secrets = await own.webhook_secrets(1)
    assert secrets is not None
    assert outcome is Registration.REGISTERED
    updated = [r for r in webex.written if r.method == "PUT"]
    assert [r.url.path for r in updated] == ["/v1/webhooks/Y2-started"]
    assert json.loads(updated[0].content)["secret"] == secrets.current


async def test_the_log_counts_webhooks_and_refusals_and_never_a_host() -> None:
    """A stale unfiltered webhook is a line of the report, not a webhook of a host account."""
    unfiltered = {
        "id": "Y2-all",
        "targetUrl": f"{BASE}/webhooks/webex/demo",
        "resource": "meetings",
        "event": "started",
        "status": "active",
    }
    webhooks, _ = await _webhooks(Webex([unfiltered], status=403))

    with capture_logs() as logs:
        outcome = await webhooks.register_meetings(1, "demo", [HOST])

    assert outcome is Registration.REFUSED
    [line] = [entry for entry in logs if entry["event"] == "webhook.organisation_registered"]
    assert (line["webhooks"], line["refused"]) == (4, 4)
    assert HOST not in json.dumps(line)
