import json
from datetime import timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from structlog.testing import capture_logs

from app.adapters.webex_auth import (
    CREDENTIAL_NAME,
    AuthorizedClient,
    ServiceAppConfig,
    WebexTokens,
    http_failure,
)
from app.domain.audit import Category
from app.domain.ports import IntegrationError
from app.domain.security_log import SecurityLog
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeRequestLog
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.fakes.tokens import MemoryTokenStore
from tests.support.domain import NOW

CONFIG = ServiceAppConfig("client-1", "client-secret", "bootstrap-refresh")


class FakeWebex:
    """Answers the token endpoint and one API path; records what it received."""

    def __init__(self) -> None:
        self.refreshes: list[dict[str, list[str]]] = []
        self.api_tokens: list[str] = []
        self.token_status = 200
        self.api_statuses: list[int] = [200]
        self.counter = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/access_token":
            self.refreshes.append(parse_qs(request.content.decode()))
            self.counter += 1
            if self.token_status != 200:
                return httpx.Response(self.token_status)
            return httpx.Response(
                200,
                json={
                    "access_token": f"access-{self.counter}",
                    "expires_in": 1209600,
                    "refresh_token": f"refresh-{self.counter}",
                    "refresh_token_expires_in": 7776000,
                },
            )
        self.api_tokens.append(request.headers["authorization"])
        status = self.api_statuses.pop(0) if self.api_statuses else 200
        return httpx.Response(status, json={"ok": True})


@pytest.fixture
def webex() -> FakeWebex:
    return FakeWebex()


def _tokens(webex: FakeWebex, store: MemoryTokenStore, clock: FixedClock) -> WebexTokens:
    http = httpx.AsyncClient(transport=httpx.MockTransport(webex.handler))
    return WebexTokens(CONFIG, http, store, clock)


async def test_first_use_refreshes_with_the_bootstrap_token(webex: FakeWebex) -> None:
    store, clock = MemoryTokenStore(), FixedClock(NOW)
    tokens = _tokens(webex, store, clock)

    assert await tokens.access_token() == "access-1"
    assert await tokens.access_token() == "access-1"  # cached while valid

    assert webex.refreshes == [
        {
            "grant_type": ["refresh_token"],
            "client_id": ["client-1"],
            "client_secret": ["client-secret"],
            "refresh_token": ["bootstrap-refresh"],
        }
    ]
    stored = store.values[CREDENTIAL_NAME]
    assert stored["refresh_token"] == "refresh-1"
    assert "client-secret" not in json.dumps(stored)


async def test_tokens_are_refreshed_before_they_expire(webex: FakeWebex) -> None:
    store, clock = MemoryTokenStore(), FixedClock(NOW)
    tokens = _tokens(webex, store, clock)
    await tokens.access_token()
    clock.advance(timedelta(days=14) - timedelta(minutes=4))

    assert await tokens.access_token() == "access-2"
    assert webex.refreshes[1]["refresh_token"] == ["refresh-1"]  # the rotated one


async def test_refused_refresh_is_not_retryable(webex: FakeWebex) -> None:
    webex.token_status = 400
    tokens = _tokens(webex, MemoryTokenStore(), FixedClock(NOW))

    with pytest.raises(IntegrationError) as error:
        await tokens.access_token()
    assert (error.value.code, error.value.retryable) == ("unauthorized", False)


@pytest.mark.parametrize(
    ("status", "reason", "detail"),
    [(400, "unauthorized", "status:400"), (503, "unreachable", "status:503")],
)
async def test_a_failing_refresh_is_a_security_event(
    webex: FakeWebex, status: int, reason: str, detail: str
) -> None:
    # ADR 0034, AU-4: global, category security, one per window however often it fails.
    webex.token_status = status
    uow, clock = InMemoryUnitOfWork(State()), FixedClock(NOW)
    http = httpx.AsyncClient(transport=httpx.MockTransport(webex.handler))
    tokens = WebexTokens(
        CONFIG, http, MemoryTokenStore(), clock, SecurityLog(uow, clock, timedelta(minutes=15))
    )

    for _ in range(3):
        with pytest.raises(IntegrationError):
            await tokens.access_token()

    (event,) = uow.state.audit
    assert (event.action, event.reason, event.detail) == ("webex.token_refresh", reason, detail)
    assert (event.category, event.group) == (Category.SECURITY, None)


async def test_health_warns_two_weeks_before_the_refresh_token_expires(webex: FakeWebex) -> None:
    store, clock = MemoryTokenStore(), FixedClock(NOW)
    tokens = _tokens(webex, store, clock)
    await tokens.access_token()

    assert not (await tokens.health()).refresh_expiring_soon
    clock.advance(timedelta(days=80))
    assert (await tokens.health()).refresh_expiring_soon


async def test_a_401_refreshes_once_and_repeats_the_call(webex: FakeWebex) -> None:
    webex.api_statuses = [401, 200]
    store, clock = MemoryTokenStore(), FixedClock(NOW)
    http = httpx.AsyncClient(transport=httpx.MockTransport(webex.handler))
    client = AuthorizedClient(http, WebexTokens(CONFIG, http, store, clock))

    response = await client.request("GET", "https://webexapis.com/v1/meetings")

    assert response.status_code == 200
    assert webex.api_tokens == ["Bearer access-1", "Bearer access-2"]


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [(429, "rate_limited", True), (503, "server_error", True), (400, "rejected_400", False)],
)
async def test_failures_map_to_codes(
    webex: FakeWebex, status: int, code: str, retryable: bool
) -> None:
    webex.api_statuses = [status]
    http = httpx.AsyncClient(transport=httpx.MockTransport(webex.handler))
    client = AuthorizedClient(http, WebexTokens(CONFIG, http, MemoryTokenStore(), FixedClock(NOW)))

    with pytest.raises(IntegrationError) as error:
        await client.request("POST", "https://webexapis.com/v1/meetings", json={})
    assert (error.value.code, error.value.retryable) == (code, retryable)


def test_a_refusal_logs_webexs_reason_and_tracking_id_without_addresses() -> None:
    request = httpx.Request("POST", "https://webexapis.com/v1/meetings")
    body = {
        "message": "Host host@example.org is not a valid user.",
        "errors": [{"description": "Host host@example.org is not a valid user."}],
        "trackingId": "ROUTER_123",
    }
    response = httpx.Response(400, json=body, request=request)

    with capture_logs() as logs:
        error = http_failure(response, explain=True)

    assert error.code == "rejected_400"
    assert logs[0]["tracking_id"] == "ROUTER_123"
    assert logs[0]["reason"] == "Host *** is not a valid user."
    assert "example.org" not in str(logs)


def test_the_specific_descriptions_win_over_the_generic_message() -> None:
    # Recorded on 2026-10-30: Webex's message says "see 'errors'"; the description says why.
    request = httpx.Request("POST", "https://webexapis.com/v1/meetings")
    body = {
        "message": "The request could not be understood by the server due to malformed syntax. "
        "See 'errors' for more details.",
        "errors": [
            {
                "description": "timezone 'Europe/Amsterdam' and timezone offset in "
                "'2026-10-31T13:43:04+00:00' do not match"
            }
        ],
        "trackingId": "ROUTERGW_c9b1",
    }
    response = httpx.Response(400, json=body, request=request)

    with capture_logs() as logs:
        error = http_failure(response, explain=True)

    expected = (
        "timezone 'Europe/Amsterdam' and timezone offset in '2026-10-31T13:43:04+00:00' "
        "do not match"
    )
    assert logs[0]["reason"] == expected
    assert error.reason == expected


def test_without_explain_only_the_tracking_id_is_logged_and_the_error_has_no_reason() -> None:
    request = httpx.Request("POST", "https://webexapis.com/v1/tasks")
    body = {"message": "Invalid value Ada for firstName", "trackingId": "ROUTER_456"}
    response = httpx.Response(400, json=body, request=request)

    with capture_logs() as logs:
        error = http_failure(response)

    assert (logs[0]["reason"], logs[0]["tracking_id"]) == ("", "ROUTER_456")
    assert "Ada" not in str(logs)
    assert error.reason == ""  # participant data may be echoed: never kept


def test_a_refusal_without_a_json_body_still_logs_the_status() -> None:
    request = httpx.Request("POST", "https://webexapis.com/v1/meetings")
    response = httpx.Response(400, text="<html>bad</html>", request=request)

    with capture_logs() as logs:
        http_failure(response, explain=True)

    assert (logs[0]["status"], logs[0]["reason"], logs[0]["tracking_id"]) == (400, "", "")


async def test_a_new_bootstrap_token_replaces_the_stored_tokens(webex: FakeWebex) -> None:
    store, clock = MemoryTokenStore(), FixedClock(NOW)
    http = httpx.AsyncClient(transport=httpx.MockTransport(webex.handler))
    await WebexTokens(CONFIG, http, store, clock).access_token()

    renewed = ServiceAppConfig("client-1", "client-secret", "new-bootstrap-refresh")
    token = await WebexTokens(renewed, http, store, clock).access_token()

    assert token == "access-2"
    assert webex.refreshes[1]["refresh_token"] == ["new-bootstrap-refresh"]
    assert "new-bootstrap-refresh" not in json.dumps(store.values[CREDENTIAL_NAME])


def _reporting(handler: object, log: FakeRequestLog) -> AuthorizedClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]
    return AuthorizedClient(
        http, WebexTokens(CONFIG, http, MemoryTokenStore(), FixedClock(NOW)), log
    )


def _api(status: int, body: dict[str, object] | None = None, tracking: str = "") -> object:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/access_token":
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        headers = {"trackingid": tracking} if tracking else {}
        return httpx.Response(status, json=body or {}, headers=headers)

    return handler


async def test_every_request_is_reported_without_query_or_body() -> None:
    log = FakeRequestLog()
    client = _reporting(_api(204, tracking="ROUTER_1"), log)

    await client.request(
        "DELETE",
        "https://webexapis.com/v1/meetings/m1",
        params={"hostEmail": "host@example.nl"},
    )

    [record] = log.records
    assert (record.method, record.path, record.status, record.error, record.tracking_id) == (
        "DELETE",
        "/v1/meetings/m1",
        204,
        "",
        "ROUTER_1",
    )
    assert "host" not in repr(record)


async def test_a_refusal_is_reported_with_its_code_and_the_tracking_id_of_the_body() -> None:
    log = FakeRequestLog()
    client = _reporting(_api(400, {"message": "bad", "trackingId": "ROUTER_2"}), log)

    with pytest.raises(IntegrationError):
        await client.request("POST", "https://webexapis.com/v1/meetings", json={"title": "x"})

    [record] = log.records
    assert (record.status, record.error, record.tracking_id) == (400, "rejected_400", "ROUTER_2")


async def test_an_unreachable_platform_is_reported_with_status_zero() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/access_token":
            return httpx.Response(200, json={"access_token": "a", "expires_in": 3600})
        raise httpx.ConnectError("down")

    log = FakeRequestLog()
    with pytest.raises(IntegrationError):
        await _reporting(down, log).request("POST", "https://webexapis.com/v1/meetings")

    assert [(r.status, r.error) for r in log.records] == [(0, "unreachable")]


async def test_a_request_that_is_not_counted_is_logged_without_a_platform() -> None:
    log = FakeRequestLog()
    client = _reporting(_api(403, {"message": "no"}), log)

    await client.request("GET", "https://webexapis.com/v1/people", ok=(200, 403), counted=False)
    await client.request("GET", "https://webexapis.com/v1/people", ok=(200, 403))

    assert [(r.status, r.platform) for r in log.records] == [(403, None), (403, "webex")]


async def test_a_failing_request_log_never_fails_the_request() -> None:
    client = _reporting(_api(200), FakeRequestLog(RuntimeError("database locked")))

    response = await client.request("GET", "https://webexapis.com/v1/meetings")

    assert response.status_code == 200


def test_a_request_host_names_its_platform() -> None:
    """ADR 0082 point 7: the health counts a request for the connection its host belongs to."""
    from app.adapters.webex_auth import platform_of_host

    assert platform_of_host("api.wxcc-eu1.cisco.com") == "wxcc"
    assert platform_of_host("webexapis.com") == "webex"


def test_a_reason_given_as_a_plain_sentence_is_kept() -> None:
    """The Flow API's ``errors`` holds sentences, not objects (seen on a tenant, 2026-12-21)."""
    body = {"status": 400, "errors": ["The provided request body is not readable"], "error": None}
    request = httpx.Request("POST", "https://api.example/v2/flows:import")

    error = http_failure(httpx.Response(400, json=body, request=request), explain=True)

    assert (error.code, error.reason) == (
        "rejected_400",
        "The provided request body is not readable",
    )
