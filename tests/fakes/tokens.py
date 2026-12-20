"""In-memory token store and Webex Service App tokens on a mock transport, for adapter tests.

The fake token endpoint at ``/v1/access_token`` always answers; every other request goes to the
handler the test passes.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from app.adapters.webex_auth import AuthorizedClient, ServiceAppConfig, WebexTokens
from app.domain.ports import RequestLog
from tests.fakes.clock import FixedClock

ACCESS_TOKEN = "access-token-value-never-printed"  # noqa: S105 - test value
"""The access token ``webex_tokens`` hands out: a report or log line that shows it leaks it."""


class MemoryTokenStore:
    def __init__(self) -> None:
        self.values: dict[str, dict[str, Any]] = {}

    async def get(self, name: str) -> dict[str, Any] | None:
        return self.values.get(name)

    async def put(self, name: str, value: dict[str, Any], now: datetime) -> None:
        self.values[name] = value


def webex_client(
    route: Callable[[httpx.Request], httpx.Response],
    clock: FixedClock,
    *,
    refresh_token: str = "r",  # noqa: S107 - test value
) -> tuple[WebexTokens, httpx.AsyncClient]:
    """Return Service App tokens in an empty store and the client they share with the API.

    Every request, the token refresh too, is answered by ``route``; ``refresh_token`` is the
    Service App's bootstrap refresh token.
    """
    http = httpx.AsyncClient(transport=httpx.MockTransport(route))
    config = ServiceAppConfig("c", "s", refresh_token)
    tokens = WebexTokens(config, http, MemoryTokenStore(), clock)
    return tokens, http


def webex_tokens(
    handler: Callable[[httpx.Request], httpx.Response], clock: FixedClock
) -> tuple[WebexTokens, httpx.AsyncClient]:
    """Return tokens whose refresh always hands out ``ACCESS_TOKEN``, and the shared client.

    Every other request must carry that token as its bearer, and is answered by ``handler``.
    """

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/access_token":
            return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600})
        assert request.headers["authorization"] == f"Bearer {ACCESS_TOKEN}"
        return handler(request)

    return webex_client(route, clock)


def authorized_client(
    handler: Callable[[httpx.Request], httpx.Response],
    request_log: RequestLog | None = None,
) -> AuthorizedClient:
    """Return a client on ``webex_tokens``: its API calls carry the bearer and go to ``handler``.

    With ``request_log`` every request it makes is reported there.
    """
    tokens, http = webex_tokens(handler, FixedClock(datetime(2026, 1, 1, 8, 0, tzinfo=UTC)))
    return AuthorizedClient(http, tokens, request_log)


REVOKED_REFRESH_TOKEN = "refresh-token-value-never-printed"  # noqa: S105 - test value
"""The refresh token of ``revoked_tokens``: a report or log line that shows it leaks it."""

REVOKED_REASON = "invalid_grant: the refresh token was revoked in Control Hub (reason-text)"
"""Webex's own words on the refused refresh: they stay out of the report and the logs."""

REVOKED_SECRETS = (ACCESS_TOKEN, REVOKED_REFRESH_TOKEN, REVOKED_REASON)
"""What no page, report or log line of a check on ``revoked_tokens`` may show."""


def revoked_tokens(
    clock: FixedClock, *, first_refresh: bool = True
) -> tuple[WebexTokens, httpx.AsyncClient]:
    """Return tokens whose Service App was re-authorised in Control Hub, and the shared client.

    The token endpoint hands out ``ACCESS_TOKEN`` once (``first_refresh``) and refuses every
    later refresh with a 400 and ``REVOKED_REASON``; every API call answers 401, as the old
    access token is dead. Without ``first_refresh`` the very first refresh is refused already.
    """
    handed_out: list[str] = []

    def route(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/access_token":
            if first_refresh and not handed_out:
                handed_out.append(ACCESS_TOKEN)
                return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600})
            return httpx.Response(400, json={"error": REVOKED_REASON})
        return httpx.Response(401, json={"message": REVOKED_REASON})

    return webex_client(route, clock, refresh_token=REVOKED_REFRESH_TOKEN)
