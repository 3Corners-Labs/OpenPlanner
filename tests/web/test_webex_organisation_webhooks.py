"""An organisation's own Meetings address, ``/webhooks/webex/{org}`` (ADR 0131 point 7, 11).

It passes the one gate of ADR 0124 with the organisation's own secret, finds a meeting only among
its own bookings, and answers a delivery test of its page without ever raising the alarm.
"""

import httpx
from pydantic import SecretStr

from app.adapters.webex_connections import SealedWebexConnections
from app.adapters.webhook_selftest import SELFTEST_PREFIX
from app.adapters.webhooks import event_body, sign_webex
from app.domain.integration import EventKind, EventOutcome
from app.domain.webhook_ledger import AddressKey, Delivered, WebhookLedger
from tests.support.admin_site import SAME_ORIGIN, Site, set_settings
from tests.support.contact_center_site import PAGE
from tests.support.webex_site import connect_webex

ADDRESS = "/webhooks/webex/demo"
OTHER = "/webhooks/webex/andere"
DEMO = AddressKey("webex", "demo")


class _Handling:
    """Stands in for the integration service: remembers what the route asked it to look up."""

    def __init__(self, outcome: EventOutcome = EventOutcome.UNKNOWN) -> None:
        self.outcome = outcome
        self.asked: list[tuple[str, EventKind, int | None]] = []

    async def record_meeting_event(
        self, meeting_id: str, kind: EventKind, *args: object, **kwargs: object
    ) -> EventOutcome:
        organisation = kwargs.get("organisation_id")
        assert organisation is None or isinstance(organisation, int)
        self.asked.append((meeting_id, kind, organisation))
        return self.outcome


def _ledger(site: Site) -> WebhookLedger:
    ledger: WebhookLedger = site.app.state.webhook_ledger
    return ledger


async def _secret(site: Site) -> str:
    connections: SealedWebexConnections = site.app.state.webex_connections
    secrets = await connections.webhook_secrets(1)
    assert secrets is not None
    return secrets.current


def _body(meeting: str = "meeting-1") -> bytes:
    return event_body({"resource": "meetings", "event": "ended", "data": {"id": meeting}})


async def _post(
    site: Site, path: str, body: bytes, secret: str, content_type: str = "application/json"
) -> httpx.Response:
    headers = sign_webex(body, secret) | {"content-type": content_type}
    return await site.browser().client.post(path, content=body, headers=headers)


async def test_the_address_does_not_exist_without_a_connection_or_for_a_made_up_organisation(
    site: Site,
) -> None:
    body = _body()
    headers = sign_webex(body, "any-secret")

    for path in (ADDRESS, OTHER, "/webhooks/webex/nergens", "/webhooks/webex/Not%20A%20Slug"):
        response = await site.client.post(path, content=body, headers=headers)
        assert (response.status_code, response.content) == (404, b""), path

    # The unknown ones are counted under the platform, never under the slug the caller made up.
    assert _ledger(site).view(DEMO) is None


async def test_a_signed_event_is_accepted_and_the_meeting_is_looked_up_for_that_organisation(
    site: Site,
) -> None:
    handling = _Handling()
    site.app.state.integration_service = handling
    await connect_webex(site)

    response = await _post(site, ADDRESS, _body("meeting-7"), await _secret(site))

    assert (response.status_code, response.content) == (204, b"")
    assert handling.asked == [("meeting-7", EventKind.MEETING_ENDED, 1)]
    assert _ledger(site).view(DEMO).outcomes == {Delivered.UNKNOWN_WORK.value: 1}


async def test_the_secret_of_another_address_does_not_verify_here(site: Site) -> None:
    """The installation's secret, a wrong one and the one of another organisation: 401."""
    await connect_webex(site)
    body = _body()

    for secret in ("webex-secret", "not-the-secret", "x" * 43):
        response = await _post(site, ADDRESS, body, secret)
        assert (response.status_code, response.content) == (401, b""), secret


async def test_a_delivery_test_is_a_test_and_never_unknown_work(site: Site) -> None:
    """ADR 0131 point 11: signed with the address's secret, the self-test prefix is recognised."""
    handling = _Handling()
    site.app.state.integration_service = handling
    await connect_webex(site)
    secret = await _secret(site)

    tested = await _post(site, ADDRESS, _body(f"{SELFTEST_PREFIX}abc123"), secret)

    assert (tested.status_code, tested.content) == (204, b"")
    assert handling.asked == []
    view = _ledger(site).view(DEMO)
    assert view.outcomes == {Delivered.TEST.value: 1}
    assert view.last_accepted is None


async def test_an_unsigned_event_with_the_prefix_is_an_ordinary_refusal(site: Site) -> None:
    handling = _Handling()
    site.app.state.integration_service = handling
    await connect_webex(site)

    refused = await _post(site, ADDRESS, _body(f"{SELFTEST_PREFIX}abc123"), "wrong-secret")

    assert (refused.status_code, refused.content) == (401, b"")
    assert handling.asked == []
    assert Delivered.TEST.value not in _ledger(site).view(DEMO).outcomes


async def test_the_installation_address_does_not_treat_the_prefix_as_a_test(site: Site) -> None:
    """Only an organisation's own address recognises a test: the installation's is unchanged."""
    set_settings(site, webex_webhook_secret=SecretStr("webex-secret"))
    handling = _Handling()
    site.app.state.integration_service = handling
    body = _body(f"{SELFTEST_PREFIX}abc123")

    response = await site.browser().client.post(
        "/webhooks/webex", content=body, headers=sign_webex(body, "webex-secret")
    )

    assert response.status_code == 204
    assert [meeting for meeting, _, _ in handling.asked] == [f"{SELFTEST_PREFIX}abc123"]
    assert handling.asked[0][2] is None


async def test_removing_the_connection_removes_the_address(site: Site) -> None:
    await connect_webex(site)
    secret = await _secret(site)
    assert (await _post(site, ADDRESS, _body(), secret)).status_code == 204

    removed = await site.client.post(f"{PAGE}/webex/delete", headers=SAME_ORIGIN)

    assert removed.status_code == 303
    assert (await _post(site, ADDRESS, _body(), secret)).status_code == 404
