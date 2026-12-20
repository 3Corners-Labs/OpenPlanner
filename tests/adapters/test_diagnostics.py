"""``wxcc-check`` probes: status per call, the likely missing scope, never a token or a body.

The responses are recorded from the product owner's environment on 2026-10-24 (status codes
only; bodies replaced by the documented error shape).
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from structlog.testing import capture_logs

from app.adapters.diagnostics import (
    NIL_TASK_ID,
    CheckResult,
    format_report,
    passed,
    probes,
    run_checks,
)
from app.domain.guest_access import CHECK_SUBJECT, NEUTRAL_TERM
from tests.fakes.clock import FixedClock
from tests.fakes.tokens import (
    ACCESS_TOKEN,
    REVOKED_SECRETS,
    revoked_tokens,
    webex_client,
    webex_tokens,
)

WEBEX = "https://webexapis.com/v1"
WXCC = "https://api.wxcc-eu1.cisco.com"
BODY_WITH_PII = {"items": [{"hostEmail": "host@example.nl", "title": "Ada Lovelace"}]}


CLOCK = FixedClock(datetime(2026, 10, 24, 12, 0, tzinfo=UTC))


async def _check(handler: Callable[[httpx.Request], httpx.Response]) -> list[CheckResult]:
    tokens, http = webex_tokens(handler, CLOCK)
    return (await run_checks(http, tokens, probes(WEBEX, WXCC), CLOCK)).results


def _today(request: httpx.Request) -> httpx.Response:
    """The real environment on 2026-10-24: Webex works, every WxCC call is refused."""
    if request.url.host == "webexapis.com":
        return httpx.Response(200, json=BODY_WITH_PII)
    return httpx.Response(403, json={"error": {"key": "403", "message": ["Forbidden"]}})


async def test_todays_environment_reports_the_missing_wxcc_scopes() -> None:
    results = await _check(_today)

    by_name = {r.name: r for r in results}
    assert by_name["token refresh"].ok
    assert by_name["GET /meetings"].status == 200
    assert by_name["GET /meetings"].ok
    subscriptions = by_name["GET /v2/subscriptions"]
    assert (subscriptions.status, subscriptions.ok) == (403, False)
    assert "cjp:config_read" in subscriptions.hint
    assert "cjp:config_read" in by_name["GET /v2/event-types"].hint
    assert by_name["GET /v2/event-types"].required
    assert "cjp:task_write" in by_name["POST /v2/tasks (empty body)"].hint
    assert "cjp:user" in by_name["POST /v1/tasks/{nil}/end"].hint


async def test_harmless_probes_count_validation_errors_as_authorised() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            # Authorised but invalid: the empty work item and the unknown task are refused.
            return httpx.Response(400 if request.url.path == "/v2/tasks" else 404)
        return httpx.Response(200, json={"data": []})

    results = await _check(handler)

    assert all(r.ok for r in results), [r for r in results if not r.ok]
    posts = [r for r in seen if r.method == "POST"]
    assert {p.url.path for p in posts} == {
        "/v2/tasks",
        f"/v2/tasks/{NIL_TASK_ID}/messages",
        f"/v1/tasks/{NIL_TASK_ID}/end",
    }
    assert all(p.content in (b"{}", b"") for p in posts)  # nothing is created or ended
    search = next(r for r in seen if r.url.path == "/v1/tasks")
    assert search.url.params["pageSize"] == "1"
    assert "channelTypes" not in search.url.params  # workitem is not a searchable type


async def test_refused_refresh_token_skips_the_api_calls() -> None:
    def route(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/access_token", "no API call without a token"
        return httpx.Response(400, json={"error": "invalid_grant"})

    tokens, http = webex_client(route, CLOCK)

    results = (await run_checks(http, tokens, probes(WEBEX, WXCC), CLOCK)).results

    assert [(r.name, r.ok) for r in results] == [("token refresh", False)]
    assert "WEBEX_REFRESH_TOKEN" in results[0].hint


async def test_unreachable_host_is_reported_without_details() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("name resolution failed for secret-host")

    tokens, http = webex_tokens(handler, CLOCK)

    results = (
        await run_checks(http, tokens, probes(WEBEX, None), FixedClock(datetime.now(UTC)))
    ).results

    meetings = next(r for r in results if r.name == "GET /meetings")
    assert (meetings.status, meetings.ok, meetings.hint) == (
        None,
        False,
        "unreachable (ConnectError)",
    )
    assert not any(r.name.startswith(("GET /v2", "POST /v")) for r in results)  # no WxCC host


async def test_a_401_retries_once_with_a_fresh_token() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return httpx.Response(401 if len(calls) == 1 else 200, json={})

    tokens, http = webex_tokens(handler, CLOCK)

    run = await run_checks(http, tokens, probes(WEBEX, None)[:1], FixedClock(datetime.now(UTC)))

    assert calls == ["/v1/meetings", "/v1/meetings"]
    assert run.results[-1].ok
    assert run.token == ACCESS_TOKEN  # the fresh token, for the checks that follow


async def test_a_refused_refresh_after_a_401_is_a_failed_line_not_a_crash() -> None:
    # The Service App was re-authorised in Control Hub: the cached token answers 401 and
    # Webex refuses the refresh (seen on the test host on 2026-12-20).
    tokens, http = revoked_tokens(CLOCK)

    with capture_logs() as logs:
        results = (await run_checks(http, tokens, probes(WEBEX, WXCC), CLOCK)).results

    assert results[0] == CheckResult("token refresh", None, True, "ok")
    refused = results[1]
    assert (refused.name, refused.status, refused.ok, refused.required) == (
        "GET /meetings",
        None,
        False,
        True,
    )
    assert "generate new tokens for the Service App" in refused.hint
    assert len(results) == 2, "the check stops at the refused refresh"
    assert not passed(results)
    shown = f"{format_report(results)}{logs}"
    for secret in REVOKED_SECRETS:
        assert secret not in shown


async def test_a_refused_refresh_fails_even_a_secondary_probe() -> None:
    tokens, http = revoked_tokens(CLOCK)
    v1_only = [p for p in probes(WEBEX, WXCC) if not p.required]

    run = await run_checks(http, tokens, v1_only, CLOCK)

    assert [(r.ok, r.required) for r in run.results[1:]] == [(False, True)]
    assert not passed(run.results)
    assert run.token is None  # nothing may follow the probes with the dead token


async def test_a_refused_first_refresh_names_the_new_tokens_too() -> None:
    tokens, http = revoked_tokens(CLOCK, first_refresh=False)

    results = (await run_checks(http, tokens, probes(WEBEX, WXCC), CLOCK)).results

    assert [(r.name, r.status, r.ok) for r in results] == [("token refresh", None, False)]
    assert "generate new tokens for the Service App" in results[0].hint


def test_report_has_status_and_hint_but_no_token_or_body() -> None:
    results = [
        CheckResult("token refresh", None, True, "ok"),
        CheckResult("GET /meetings", 200, True, "ok"),
        CheckResult("GET /v2/subscriptions", 403, False, "needs cjp:config_read"),
    ]

    report = format_report(results)

    assert "GET /v2/subscriptions" in report
    assert "403" in report
    assert "cjp:config_read" in report
    assert "FAIL" in report
    assert "OK" in report
    assert ACCESS_TOKEN not in report
    assert "Ada" not in report
    assert "host@" not in report


async def test_v2_is_primary_and_v1_probes_only_warn() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/v1/") and request.url.host != "webexapis.com":
            return httpx.Response(403)
        if request.method == "POST":
            return httpx.Response(400)
        return httpx.Response(200, json={"data": []})

    results = await _check(handler)

    names = [r.name for r in results]
    assert names.index("POST /v2/tasks (empty body)") < names.index("POST /v1/tasks/{nil}/end")
    assert passed(results)
    report = format_report(results)
    assert "WARN  POST /v1/tasks/{nil}/end" in report
    assert "FAIL" not in report


async def test_without_the_embedded_call_there_is_no_guest_probe() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json={})

    tokens, http = webex_tokens(handler, CLOCK)
    results = (await run_checks(http, tokens, probes(WEBEX, None), CLOCK)).results

    assert "/v1/guests/token" not in seen
    assert not [r for r in results if "guest" in r.name]


async def test_the_guest_probe_sends_the_one_fixed_subject_and_nothing_else() -> None:
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/guests/token":
            bodies.append(json.loads(request.content))
        return httpx.Response(200, json={})

    tokens, http = webex_tokens(handler, CLOCK)
    await run_checks(http, tokens, probes(WEBEX, None, guest=True), CLOCK)
    await run_checks(http, tokens, probes(WEBEX, None, guest=True), CLOCK)

    assert bodies == [{"subject": CHECK_SUBJECT, "displayName": NEUTRAL_TERM}] * 2


async def test_a_refused_guest_token_fails_the_check() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403 if request.url.path == "/v1/guests/token" else 200, json={})

    tokens, http = webex_tokens(handler, CLOCK)

    results = (await run_checks(http, tokens, probes(WEBEX, None, guest=True), CLOCK)).results

    guest = next(r for r in results if r.name == "POST /guests/token")
    assert (guest.ok, guest.required) == (False, True)
    assert "guest-issuer:read" in guest.hint
    assert passed(results) is False
