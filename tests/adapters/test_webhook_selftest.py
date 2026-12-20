"""Webhook delivery self-test: signed test events reach OpenPlanner and touch nothing."""

import json
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.diagnostics import passed
from app.adapters.webhook_selftest import (
    Delivery,
    Outcome,
    deliveries_from_report,
    deliveries_passed,
    deliveries_to_report,
    delivery_checks,
    self_test,
)
from app.config import Settings
from tests.fakes.clock import FixedClock
from tests.support.app_client import app_client
from tests.support.database import migrated_database
from tests.support.domain import NOW

SECRET = "s" * 32  # test value
BASE = "https://openplanner.example.nl"


@pytest.fixture
def configured(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    return settings.model_copy(
        update={
            "database_url": migrated_database(tmp_path, monkeypatch, "selftest"),
            "webex_webhook_secret": SecretStr(SECRET),
            "wxcc_webhook_secret": SecretStr(SECRET),
        }
    )


async def _against_app(
    settings: Settings, webex_secret: str | None, wxcc_secret: str | None
) -> list[Delivery]:
    """Run the self-test against the real application in-process."""
    # The self-test sends absolute addresses on BASE.
    async with app_client(settings, FixedClock(NOW)) as http:
        return await self_test(
            http, BASE, webex_secret=webex_secret, wxcc_secret=wxcc_secret, now=NOW
        )


async def test_signed_events_are_accepted_and_unsigned_ones_refused(configured: Settings) -> None:
    results = await _against_app(configured, SECRET, SECRET)

    assert [(r.endpoint, r.signed, r.status, r.outcome) for r in results] == [
        ("webex", True, 204, Outcome.DELIVERED),
        ("webex", False, 401, Outcome.REFUSED),
        ("wxcc", True, 204, Outcome.DELIVERED),
        ("wxcc", False, 401, Outcome.REFUSED),
    ]
    assert passed(delivery_checks(results))


async def test_a_different_secret_in_web_is_named(configured: Settings) -> None:
    results = await _against_app(configured, "other", None)

    assert results[0].outcome is Outcome.SIGNATURE_REFUSED
    assert [r.endpoint for r in results] == ["webex", "webex"]
    checks = delivery_checks(results)
    assert not passed(checks)
    assert "differs from the web container's" in checks[0].hint


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (404, Outcome.NOT_FOUND),
        (429, Outcome.RATE_LIMITED),
        (530, Outcome.PROXY_ERROR),
        (302, Outcome.UNEXPECTED),
    ],
)
async def test_what_a_status_means_is_reported(status: int, outcome: Outcome) -> None:
    def route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        results = await self_test(http, BASE, webex_secret=SECRET, wxcc_secret=None, now=NOW)

    assert results[0].outcome is outcome
    assert results[0].status == status


async def test_an_unreachable_base_url_is_reported_without_a_status() -> None:
    def route(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        results = await self_test(http, BASE, webex_secret=None, wxcc_secret=SECRET, now=NOW)

    assert {(r.endpoint, r.status, r.outcome) for r in results} == {
        ("wxcc", None, Outcome.UNREACHABLE)
    }
    assert "WEBHOOK_BASE_URL (ConnectError)" in delivery_checks(results)[0].hint


async def test_an_endpoint_that_accepts_unsigned_events_fails() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(204))
    ) as http:
        results = await self_test(http, BASE, webex_secret=SECRET, wxcc_secret=None, now=NOW)

    assert results[1].outcome is Outcome.UNSIGNED_ACCEPTED
    assert not passed(delivery_checks(results))


async def test_the_test_events_carry_no_bearer_token_and_unknown_ids() -> None:
    seen: list[httpx.Request] = []

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        await self_test(http, BASE, webex_secret=SECRET, wxcc_secret=SECRET, now=NOW)

    assert {str(r.url) for r in seen} == {f"{BASE}/webhooks/webex", f"{BASE}/webhooks/wxcc"}
    assert all("authorization" not in r.headers for r in seen)
    assert all(b"openplanner-selftest-" in r.content for r in seen)
    assert all(SECRET.encode() not in r.content for r in seen)


async def test_results_round_trip_through_the_stored_report() -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(401))
    ) as http:
        results = await self_test(http, BASE, webex_secret=SECRET, wxcc_secret=SECRET, now=NOW)

    assert deliveries_from_report(deliveries_to_report(results)) == results


async def test_a_list_of_networks_is_reported_as_the_refusal_it_is() -> None:
    """ADR 0131 point 11: a 403 is the source check, never bypassed by the test."""

    def route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403)

    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        results = await self_test(
            http,
            BASE,
            webex_secret=SECRET,
            wxcc_secret=SECRET,
            now=NOW,
            webex_path="/webhooks/webex/demo",
            wxcc_path="/webhooks/contact-center/webex_cc/demo",
        )

    assert {r.outcome for r in results} == {Outcome.NETWORK_REFUSED}
    assert [r.address for r in results] == [
        "/webhooks/webex/demo",
        "/webhooks/webex/demo",
        "/webhooks/contact-center/webex_cc/demo",
        "/webhooks/contact-center/webex_cc/demo",
    ]
    assert deliveries_from_report(deliveries_to_report(results)) == results


async def test_the_installations_addresses_keep_their_short_report() -> None:
    def route(request: httpx.Request) -> httpx.Response:
        return httpx.Response(204)

    async with httpx.AsyncClient(transport=httpx.MockTransport(route)) as http:
        results = await self_test(http, BASE, webex_secret=SECRET, wxcc_secret=None, now=NOW)

    assert {r.path for r in results} == {""}
    assert {r.address for r in results} == {"/webhooks/webex"}


# ADR 0124 point 11: the answer to a signed test event names the address the application saw.


async def test_a_signed_test_event_says_which_address_the_application_saw(
    configured: Settings,
) -> None:
    results = await _against_app(configured, SECRET, SECRET)

    signed = [r for r in results if r.signed]
    assert [r.seen for r in signed] == ["127.0.0.1", "127.0.0.1"]
    assert [r.seen for r in results if not r.signed] == ["", ""]  # a refused call learns nothing
    assert "the application saw the call come from 127.0.0.1" in "".join(
        c.hint for c in delivery_checks(results)
    )
    assert deliveries_from_report(deliveries_to_report(results)) == results


async def test_a_report_stored_before_the_address_existed_still_reads() -> None:
    old = {
        "deliveries": [
            {
                "endpoint": "webex",
                "signed": True,
                "status": 204,
                "outcome": "delivered",
                "detail": "",
                "path": "",
            }
        ]
    }

    (delivery,) = deliveries_from_report(old)

    assert delivery.seen == ""
    assert delivery.ok


@pytest.mark.parametrize(
    "claimed",
    [
        "",
        "not an address",
        "<script>1</script>",
        "10.0.0.1/8",
        "fe80::1%x",  # a scope id may hold any text
        "fe80::1%\x1b[2J",
        "fe80::1%" + "a" * 5000,
        "10.0.0.1\n10.0.0.2",
    ],
)
async def test_only_an_address_is_kept_from_the_answer(claimed: str) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(204, headers={"x-openplanner-source": claimed} if claimed else {})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        results = await self_test(http, BASE, webex_secret=SECRET, wxcc_secret=None, now=NOW)

    assert results[0].seen == ""


@pytest.mark.parametrize(
    ("claimed", "kept"),
    [
        ("198.51.100.4", "198.51.100.4"),
        ("2001:db8::7", "2001:db8::7"),
        ("2001:0db8:0000:0000:0000:0000:0000:0007", "2001:db8::7"),  # the canonical form
    ],
)
async def test_an_address_in_either_family_is_kept_in_its_canonical_form(
    claimed: str, kept: str
) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(204, headers={"x-openplanner-source": claimed})

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        results = await self_test(http, BASE, webex_secret=SECRET, wxcc_secret=None, now=NOW)

    assert results[0].seen == kept


# The portal's name beside a webhook host of its own must not serve the webhooks.

PORTAL = "https://portal.example.nl"


def _portal_answering(status: int | None) -> httpx.AsyncClient:
    """A client whose webhook host takes the events and whose portal's name answers ``status``."""

    def answer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "portal.example.nl":
            if status is None:
                raise httpx.ConnectError("no route", request=request)
            return httpx.Response(status)
        return httpx.Response(204)

    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


@pytest.mark.parametrize(
    ("status", "outcome", "ok"),
    [
        (404, Outcome.PORTAL_REFUSES, True),
        (421, Outcome.PORTAL_REFUSES, True),
        (405, Outcome.PORTAL_REFUSES, True),
        (401, Outcome.PORTAL_SERVES, False),
        (204, Outcome.PORTAL_SERVES, False),
        (403, Outcome.PORTAL_SERVES, False),
        (502, Outcome.PROXY_ERROR, False),
        (418, Outcome.UNEXPECTED, False),
        (None, Outcome.UNREACHABLE, True),  # an internal name that this server cannot reach
    ],
)
async def test_the_portals_name_must_not_serve_webhooks(
    status: int | None, outcome: Outcome, ok: bool
) -> None:
    async with _portal_answering(status) as http:
        results = await self_test(
            http, BASE, webex_secret=SECRET, wxcc_secret=None, now=NOW, portal_base=PORTAL
        )

    portal = results[-1]
    assert (portal.endpoint, portal.signed, portal.outcome, portal.ok) == (
        "portal",
        False,
        outcome,
        ok,
    )
    assert portal.address == f"{PORTAL}/webhooks/webex"


async def test_without_a_name_of_its_own_the_portal_is_not_asked() -> None:
    async with _portal_answering(404) as http:
        results = await self_test(http, BASE, webex_secret=SECRET, wxcc_secret=SECRET, now=NOW)

    assert [r.endpoint for r in results] == ["webex", "webex", "wxcc", "wxcc"]


async def test_the_portal_is_asked_with_a_wrong_signature_only_and_only_for_the_video_platform(
    configured: Settings,
) -> None:
    async with app_client(configured, FixedClock(NOW)) as http:
        results = await self_test(
            http, BASE, webex_secret=SECRET, wxcc_secret=SECRET, now=NOW, portal_base=BASE
        )

    portal = [r for r in results if r.endpoint == "portal"]
    assert len(portal) == 1
    assert portal[0].status == 401  # the application served it and refused the signature
    assert portal[0].outcome is Outcome.PORTAL_SERVES
    assert not deliveries_passed(results)


async def test_the_portals_delivery_survives_the_report_it_is_kept_in() -> None:
    async with _portal_answering(404) as http:
        results = await self_test(
            http, BASE, webex_secret=SECRET, wxcc_secret=None, now=NOW, portal_base=PORTAL
        )

    # Through the JSON the report is stored as: tuples become lists, enums strings.
    stored = json.loads(json.dumps(deliveries_to_report(results)))
    (portal,) = [d for d in deliveries_from_report(stored) if d.endpoint == "portal"]

    assert portal.outcome is Outcome.PORTAL_REFUSES
    assert portal.ok
    assert portal.expected == (Outcome.PORTAL_REFUSES, Outcome.UNREACHABLE)


async def test_the_portal_is_not_asked_without_the_video_platforms_secret() -> None:
    """Without it the address does not exist, so a 404 from the portal would prove nothing."""
    async with _portal_answering(404) as http:
        results = await self_test(
            http, BASE, webex_secret=None, wxcc_secret=SECRET, now=NOW, portal_base=PORTAL
        )

    assert [r.endpoint for r in results] == ["wxcc", "wxcc"]
