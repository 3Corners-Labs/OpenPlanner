"""Platform API hosts typed in the portal are checked at every use (ADR 0124 point 12, step 7).

The guard of ADR 0083 point 8 sits in the transport of the client that reaches the platforms, so
a name that resolves to an internal address when it is used, not only when it was saved, is
refused before anything is sent.
"""

from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.db import models  # noqa: F401 - registers the tables
from app.adapters.db.base import Base
from app.adapters.db.engine import create_engine
from app.adapters.integrations import build_integrations
from app.adapters.organisation_dispatch import OrganisationWxcc
from app.adapters.outbound import GuardedTransport, OutboundBlockedError, provider_client
from app.adapters.webex_auth import (
    AuthorizedClient,
    ServiceAppConfig,
    WebexTokens,
)
from app.adapters.webex_connect_sms import WebexConnectSmsSender
from app.config import Settings
from app.domain.channels import ChannelKind
from app.domain.contact_center import ConnectionChange, ContactCenterKind
from app.domain.ports import IntegrationError, OutboundMessage
from app.domain.security_log import SecurityLog
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeRequestLog, FakeSecrets
from tests.fakes.outbound import resolver
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.fakes.tokens import MemoryTokenStore
from tests.support.domain import NOW

HOST = "https://api.wxcc-eu2.cisco.com"
CONFIG = ServiceAppConfig(
    "client-1", "client-secret", "bootstrap-refresh", f"{HOST}/v1/access_token"
)


class Platform:
    """A stand-in for the platform that records what reached it."""

    def __init__(self) -> None:
        self.seen: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if request.url.path == "/v1/access_token":
            return httpx.Response(
                200, json={"access_token": "a", "expires_in": 3600, "refresh_token": "r"}
            )
        return httpx.Response(200, json={"ok": True})


def _client(platform: Platform, *addresses: str, allow_private: bool = False) -> httpx.AsyncClient:
    guarded = GuardedTransport(
        httpx.MockTransport(platform.handler),
        allow_private=allow_private,
        resolve=resolver(*addresses),
    )
    return httpx.AsyncClient(transport=guarded)


async def test_a_request_goes_to_the_checked_address_with_the_name_kept() -> None:
    platform = Platform()
    async with _client(platform, "8.8.8.8") as http:
        response = await http.post(
            f"{HOST}:8443/v1/meetings?a=1", json={"x": 1}, headers={"authorization": "Bearer t"}
        )

    assert response.status_code == 200
    (sent,) = platform.seen
    assert sent.url.host == "8.8.8.8"
    assert (sent.url.port, sent.url.path, sent.url.query) == (8443, "/v1/meetings", b"a=1")
    assert sent.headers["host"] == "api.wxcc-eu2.cisco.com:8443"
    assert sent.extensions["sni_hostname"] == "api.wxcc-eu2.cisco.com"
    assert sent.headers["authorization"] == "Bearer t"
    assert sent.content == b'{"x":1}'
    assert str(response.request.url).startswith(HOST)  # the caller still sees its own URL


@pytest.mark.parametrize(
    ("url", "addresses", "reason"),
    [
        (f"{HOST}/x", ("169.254.169.254",), "not_public"),
        (f"{HOST}/x", ("8.8.8.8", "10.0.0.1"), "not_public"),
        (f"{HOST}/x", ("::1",), "not_public"),
        (f"{HOST}/x", (), "unresolvable"),
        ("http://api.wxcc-eu2.cisco.com/x", ("8.8.8.8",), "not_https"),
        ("https://user:pw@api.wxcc-eu2.cisco.com/x", ("8.8.8.8",), "credentials_in_url"),
    ],
)
async def test_a_host_that_fails_the_guard_is_refused_before_anything_is_sent(
    url: str, addresses: tuple[str, ...], reason: str
) -> None:
    platform = Platform()
    async with _client(platform, *addresses) as http:
        with pytest.raises(OutboundBlockedError) as refused:
            await http.get(url)

    assert refused.value.reason == reason
    assert isinstance(refused.value, httpx.ConnectError)  # nothing was sent: the outcome is known
    assert platform.seen == []


async def test_the_name_is_resolved_again_at_every_use() -> None:
    # A host that was public when saved and points inside later (DNS rebinding) is refused then.
    platform = Platform()
    answers = [["8.8.8.8"], ["10.0.0.5"]]

    def resolve(host: str, port: int) -> list[str]:
        return answers.pop(0)

    transport = GuardedTransport(httpx.MockTransport(platform.handler), resolve=resolve)
    async with httpx.AsyncClient(transport=transport) as http:
        assert (await http.get(f"{HOST}/x")).status_code == 200
        with pytest.raises(OutboundBlockedError):
            await http.get(f"{HOST}/x")

    assert len(platform.seen) == 1


async def test_a_lab_may_use_a_stand_in_on_an_internal_host() -> None:
    platform = Platform()
    async with _client(platform, "10.0.0.5", allow_private=True) as http:
        await http.get("http://platform.internal/x")

    assert platform.seen[0].url.host == "10.0.0.5"


async def test_the_production_client_refuses_an_internal_address_without_a_network() -> None:
    async with provider_client(5.0) as http:
        with pytest.raises(OutboundBlockedError) as refused:
            await http.get("https://127.0.0.1/x")

    assert refused.value.reason == "not_public"


async def test_an_explicit_transport_is_used_as_it_is() -> None:
    platform = Platform()
    async with provider_client(5.0, transport=httpx.MockTransport(platform.handler)) as http:
        await http.get("http://platform.internal/x")

    assert len(platform.seen) == 1


@pytest.mark.parametrize(("addresses", "retryable"), [(("10.0.0.5",), False), ((), True)])
async def test_a_blocked_api_call_is_an_unreachable_platform_that_sent_nothing(
    addresses: tuple[str, ...], retryable: bool
) -> None:
    platform, log = Platform(), FakeRequestLog()
    clock = FixedClock(NOW)
    async with _client(platform, *addresses) as http:
        tokens = WebexTokens(
            CONFIG,
            httpx.AsyncClient(transport=httpx.MockTransport(platform.handler)),
            MemoryTokenStore(),
            clock,
        )
        client = AuthorizedClient(http, tokens, log)
        with pytest.raises(IntegrationError) as error:
            await client.request("GET", f"{HOST}/v1/meetings")

    assert (error.value.code, error.value.retryable, error.value.ambiguous) == (
        "unreachable",
        retryable,
        False,
    )
    assert error.value.reason == ("outbound:unresolvable" if retryable else "outbound:not_public")
    assert [r.url.path for r in platform.seen] == [
        "/v1/access_token"
    ]  # the token's, not the call's
    assert [(r.status, r.error) for r in log.records] == [(0, "unreachable")]


async def test_a_blocked_token_host_never_receives_the_secrets() -> None:
    # The refresh carries the client secret and the refresh token: the most valuable request.
    platform = Platform()
    uow, clock = InMemoryUnitOfWork(State()), FixedClock(NOW)
    async with _client(platform, "10.0.0.5") as http:
        tokens = WebexTokens(
            CONFIG, http, MemoryTokenStore(), clock, SecurityLog(uow, clock, timedelta(minutes=15))
        )
        with pytest.raises(IntegrationError) as error:
            await tokens.access_token()

    assert (error.value.code, error.value.retryable) == ("unreachable", False)
    assert platform.seen == []
    (event,) = uow.state.audit
    assert (event.reason, event.detail) == ("unreachable", "outbound:not_public")


async def test_an_organisations_typed_host_is_checked_when_its_dispatcher_calls_it() -> None:
    platform, secrets = Platform(), FakeSecrets()
    connections = SealedConnections(secrets)
    change = ConnectionChange(ContactCenterKind.WEBEX_CC, HOST, "own-client", "secret", "refresh")
    await connections.save(1, change, NOW)

    async def read_with(address: str) -> IntegrationError | None:
        platform.seen.clear()
        async with _client(platform, address) as http:
            organisations = OrganisationWxcc(
                connections, secrets, http, FixedClock(NOW), "https://webexapis.com/v1"
            )
            own = await organisations.own(1, ContactCenterKind.WEBEX_CC)
            assert own is not None
            assert own.dispatcher is not None
            try:
                await own.dispatcher.read_task("t-1")
            except IntegrationError as error:
                return error
            return None

    assert await read_with("8.8.8.8") is None
    assert [r.url.host for r in platform.seen] == ["8.8.8.8", "8.8.8.8"]  # sign-in, then the read
    refused = await read_with("10.0.0.5")
    assert refused is not None
    assert (refused.code, refused.retryable) == ("unreachable", False)
    assert platform.seen == []


async def test_the_integrations_reach_the_platforms_through_the_client_given_for_them(
    tmp_path: Path,
) -> None:
    platform = Platform()
    settings = Settings(
        environment="dev",
        webex_client_id="client",
        webex_client_secret=SecretStr("secret"),
        webex_refresh_token=SecretStr("refresh"),
        dev_settings_key_path=tmp_path / "settings.key",
    )
    engine = create_engine(f"sqlite+aiosqlite:///{tmp_path}/i.db")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    def never(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the plain client reaches no platform API")

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(never)) as plain,
        _client(platform, "10.0.0.5") as guarded,
    ):
        built = build_integrations(settings, engine, plain, FixedClock(NOW), provider_http=guarded)
        assert built.tokens is not None
        with pytest.raises(IntegrationError) as error:
            await built.tokens.access_token()
    await engine.dispose()

    assert error.value.reason == "outbound:not_public"


async def test_the_sms_gateway_an_organisation_types_is_checked_before_the_key_leaves() -> None:
    # The gateway host is typed in the portal too; the API key and the recipient go with the post.
    from app.adapters.senders import SmsGatewayConfig  # noqa: PLC0415

    platform = Platform()
    config = SmsGatewayConfig("https://gateway.example.nl", "service-key", "Demo", "31")
    message = OutboundMessage(ChannelKind.SMS, "0612345678", "", "Herinnering")
    async with _client(platform, "169.254.169.254") as http:
        with pytest.raises(IntegrationError) as error:
            await WebexConnectSmsSender(config, http).send(message)

    assert (error.value.code, error.value.retryable) == ("unreachable", False)
    assert platform.seen == []
