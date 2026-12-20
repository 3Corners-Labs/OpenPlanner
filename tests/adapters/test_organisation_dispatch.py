"""Each organisation's own WxCC dispatcher, signed in with its Webex connection (ADR 0032, 0131)."""

import json

import httpx
import pytest

from app.adapters.contact_center_connections import SealedConnections
from app.adapters.organisation_dispatch import OrganisationWxcc, ServiceAppSignIn
from app.adapters.webex_connections import SealedWebexConnections
from app.domain.calls import TaskState
from app.domain.contact_center import ConnectionChange, ContactCenterKind, Registration
from app.domain.ports import IntegrationError, VideoProvider
from app.domain.webex_connection import WebexConnectionChange, contact_center_signs_in
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeReports, FakeSecrets
from tests.support.domain import NOW

WXCC = ContactCenterKind.WEBEX_CC
WEBEX = "https://webexapis.com/v1"
OAUTH = f"{WEBEX}/access_token"
OWN = ConnectionChange(WXCC, "https://api.wxcc-eu2.cisco.com", "own-client")


def _wxcc(seen: list[httpx.Request]) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/access_token":
            return httpx.Response(
                200,
                json={"access_token": "own-access", "expires_in": 3600, "refresh_token": "next"},
            )
        return httpx.Response(404)

    return httpx.MockTransport(answer)


SERVICE_APP = WebexConnectionChange("own-client", None, "secret", "refresh")
"""The organisation's complete Webex connection: what its contact center signs in with."""


async def _organisations(
    secrets: FakeSecrets, seen: list[httpx.Request], *, webex: bool = True
) -> tuple[OrganisationWxcc, SealedConnections]:
    """Return the dispatchers; with ``webex`` the organisation has its complete connection."""
    organisations, connections, connected = _with_webex(secrets, seen)
    if webex:
        await connected.save(1, SERVICE_APP, NOW)
    return organisations, connections


async def test_the_organisation_signs_in_with_its_webex_connection_on_its_own_host() -> None:
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections = await _organisations(secrets, seen)
    await connections.save(1, OWN, NOW)

    own = await organisations.own(1, WXCC)
    assert own is not None
    dispatcher = own.dispatcher
    assert dispatcher is not None
    snapshot = await dispatcher.read_task("t-1")

    assert snapshot.state is TaskState.NONE  # the 404 of the mock
    oauth, read = seen
    assert b"client_id=own-client" in oauth.content
    assert b"refresh_token=refresh" in oauth.content
    assert read.url.host == "api.wxcc-eu2.cisco.com"
    assert read.headers["authorization"] == "Bearer own-access"
    assert secrets.values["webex-tokens:1"]["access_token"] == "own-access"
    assert "contact-center-tokens:1" not in secrets.values


async def test_the_dispatcher_is_reused_until_the_connection_changes() -> None:
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections = await _organisations(secrets, seen)
    await connections.save(1, OWN, NOW)

    first = await organisations.own(1, WXCC)
    again = await organisations.own(1, WXCC)
    await connections.save(
        1, ConnectionChange(WXCC, "https://api.wxcc-eu1.cisco.com", "own-client"), NOW
    )
    changed = await organisations.own(1, WXCC)

    assert first is not None
    assert again is not None
    assert changed is not None
    assert first.dispatcher is again.dispatcher
    assert changed.dispatcher is not first.dispatcher


async def test_without_a_complete_webex_connection_there_is_no_dispatcher() -> None:
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections = await _organisations(secrets, seen, webex=False)

    assert await organisations.own(1, WXCC) is None
    await connections.save(
        1, ConnectionChange(WXCC, "https://api.wxcc-eu2.cisco.com", "client"), NOW
    )

    own = await organisations.own(1, WXCC)
    assert own is not None
    assert own.dispatcher is None  # no Webex connection yet: its tasks wait
    assert seen == []


async def test_the_old_oauth_copy_of_the_record_is_never_read() -> None:
    """ADR 0131 point 3 (step 6): a record that still holds its copy gets no dispatcher."""
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections = await _organisations(secrets, seen, webex=False)
    await connections.save(1, OWN, NOW)
    secrets.values["contact-center:1"] |= {"client_secret": "old", "refresh_token": "old"}

    own = await organisations.own(1, WXCC)

    assert own is not None
    assert own.dispatcher is None
    assert await organisations.inventory(1) is None
    assert seen == []


ADDRESS = "https://openplanner.example/webhooks/contact-center/webex_cc/demo"


def _platform(seen: list[httpx.Request], listed: object, create: int = 200) -> httpx.MockTransport:
    """A WxCC whose subscription listing is ``listed`` and whose create answers ``create``."""

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if str(request.url) == OAUTH:
            return httpx.Response(200, json={"access_token": "own-access", "expires_in": 3600})
        if request.method == "GET":
            return httpx.Response(200, json=listed)
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(create, json={"id": "new"})

    return httpx.MockTransport(answer)


async def _registering(
    listed: object, create: int = 200
) -> tuple[OrganisationWxcc, SealedConnections, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    secrets = FakeSecrets()
    connections = SealedConnections(secrets)
    webex = SealedWebexConnections(secrets, FakeReports())
    await webex.save(1, SERVICE_APP, NOW)
    http = httpx.AsyncClient(transport=_platform(seen, listed, create))
    organisations = OrganisationWxcc(
        connections,
        secrets,
        http,
        FixedClock(NOW),
        WEBEX,
        webhook_base="https://openplanner.example",
        webex=webex,
    )
    return organisations, connections, seen


async def test_registering_replaces_the_subscription_at_the_organisations_address() -> None:
    """ADR 0032 CC-4d: a new secret takes effect; another address is never touched."""
    listed = {
        "data": [
            {"id": "old-1", "destinationUrl": ADDRESS},
            {"id": "theirs", "destinationUrl": "https://elsewhere.example/hook"},
            {"id": "../v2/x", "destinationUrl": ADDRESS},
        ]
    }
    organisations, connections, seen = await _registering(listed)
    assert await organisations.register(1, "demo") is Registration.NOT_READY
    await connections.save(1, OWN, NOW)

    assert await organisations.register(1, "demo") is Registration.REGISTERED

    assert [r.url.path for r in seen if r.method == "DELETE"] == ["/v2/subscriptions/old-1"]
    [created] = [r for r in seen if r.method == "POST" and r.url.path == "/v2/subscriptions"]
    body = json.loads(created.content)
    assert body["destinationUrl"] == ADDRESS
    assert body["secret"] == await connections.webhook_secret(1, WXCC)


async def test_a_refused_create_or_an_odd_listing_is_refused_and_an_outage_failed() -> None:
    for listed, create, expected in (
        ({"data": []}, 403, Registration.REFUSED),
        (["not", "an", "object"], 200, Registration.REFUSED),
        ({"data": []}, 503, Registration.FAILED),
    ):
        organisations, connections, seen = await _registering(listed, create)
        await connections.save(1, OWN, NOW)

        assert await organisations.register(1, "demo") is expected, (listed, create)
        if expected is Registration.REFUSED and create == 200:
            changes = [r for r in seen if r.method == "DELETE" or r.url.path == "/v2/subscriptions"]
            assert [r.method for r in changes] == ["GET"]  # nothing deleted, nothing created


def _with_webex(
    secrets: FakeSecrets, seen: list[httpx.Request]
) -> tuple[OrganisationWxcc, SealedConnections, SealedWebexConnections]:
    connections = SealedConnections(secrets)
    webex = SealedWebexConnections(secrets, FakeReports())
    http = httpx.AsyncClient(transport=_wxcc(seen))
    organisations = OrganisationWxcc(
        connections, secrets, http, FixedClock(NOW), WEBEX, webex=webex
    )
    return organisations, connections, webex


WEBEX_APP = WebexConnectionChange("webex-client", None, "w-secret", "w-refresh")


async def test_a_webex_cc_record_signs_in_with_the_complete_webex_connection() -> None:
    """ADR 0131 point 3: the OAuth fields of ``webex:{org}`` win, with their own tokens."""
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections, webex = _with_webex(secrets, seen)
    await connections.save(1, OWN, NOW)
    await webex.save(1, WEBEX_APP, NOW)

    own = await organisations.own(1, WXCC)
    assert own is not None
    assert own.dispatcher is not None
    await own.dispatcher.read_task("t-1")

    oauth, read = seen
    assert b"client_id=webex-client" in oauth.content
    assert b"refresh_token=w-refresh" in oauth.content
    assert read.url.host == "api.wxcc-eu2.cisco.com"  # the contact center's own host stays
    assert secrets.values["webex-tokens:1"]["access_token"] == "own-access"
    assert "contact-center-tokens:1" not in secrets.values


async def test_an_incomplete_webex_connection_gives_no_dispatcher() -> None:
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections, webex = _with_webex(secrets, seen)
    await connections.save(1, OWN, NOW)
    secrets.values["webex:1"] = {"client_id": "webex-client", "client_secret": "w-secret"}

    own = await organisations.own(1, WXCC)

    assert own is not None
    assert own.dispatcher is None
    assert await organisations.service_app_target(1) is None  # nothing to check yet
    assert seen == []


async def test_the_check_and_the_dispatcher_share_one_token_holder() -> None:
    """One sign-in serves both: the check after a dispatch asks Webex for no second token."""
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections, webex = _with_webex(secrets, seen)
    await connections.save(1, OWN, NOW)
    await webex.save(1, WEBEX_APP, NOW)
    own = await organisations.own(1, WXCC)
    assert own is not None
    assert own.dispatcher is not None
    await own.dispatcher.read_task("t-1")

    target = await organisations.service_app_target(1)

    assert target is not None
    assert await target.tokens.access_token() == "own-access"
    assert [str(r.url) for r in seen].count(OAUTH) == 1
    assert (target.webex_api_base, target.wxcc_api_base) == (WEBEX, OWN.api_base_url)


async def test_without_a_webex_cc_contact_center_the_check_has_no_wxcc_probes() -> None:
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, _, webex = _with_webex(secrets, seen)
    await webex.save(1, WEBEX_APP, NOW)

    target = await organisations.service_app_target(1)

    assert target is not None
    assert target.wxcc_api_base is None


async def test_a_webex_connection_on_its_own_host_signs_in_there() -> None:
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, _, webex = _with_webex(secrets, seen)
    change = WebexConnectionChange("c", "https://webex.voorbeeld.nl", "s", "r")
    await webex.save(1, change, NOW)

    target = await organisations.service_app_target(1)
    assert target is not None
    await target.tokens.access_token()

    [oauth] = seen
    assert str(oauth.url) == "https://webex.voorbeeld.nl/v1/access_token"
    assert target.webex_api_base == "https://webex.voorbeeld.nl/v1"


def test_each_token_record_keeps_its_own_holder() -> None:
    """One holder per token record: an own sign-in and the Webex connection's never swap."""
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, _, _ = _with_webex(secrets, seen)
    own = ServiceAppSignIn("own-client", "s", "r", "contact-center-tokens:1", WEBEX)
    webex = ServiceAppSignIn("webex-client", "s", "r", "webex-tokens:1", WEBEX)

    first = organisations._tokens(1, own)  # noqa: SLF001
    checked = organisations._tokens(1, webex)  # noqa: SLF001

    assert organisations._tokens(1, own) is first  # noqa: SLF001
    assert organisations._tokens(1, webex) is checked  # noqa: SLF001
    assert first is not checked


async def _delete_through(video: VideoProvider, seen: list[httpx.Request]) -> httpx.Request:
    """Delete a meeting through ``video``; return the request that reached Webex."""
    try:
        await video.delete_meeting("m-1", "host@voorbeeld.nl")
    except IntegrationError:
        pass  # the mock's 404: only the request matters here
    return seen[-1]


async def test_meetings_go_through_the_complete_webex_connection_on_its_own_host() -> None:
    """ADR 0131 step 3: the organisation's meetings sign in with its own Service App."""
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, _, webex = _with_webex(secrets, seen)
    await webex.save(1, WebexConnectionChange("c", "https://webex.voorbeeld.nl", "s", "r"), NOW)

    video = await organisations.video(1)
    assert video is not None
    meeting = await _delete_through(video, seen)

    oauth = seen[0]
    assert str(oauth.url) == "https://webex.voorbeeld.nl/v1/access_token"
    assert b"client_id=c" in oauth.content
    assert meeting.url.host == "webex.voorbeeld.nl"
    assert meeting.headers["authorization"] == "Bearer own-access"


async def test_without_a_complete_webex_connection_there_are_no_own_meetings() -> None:
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, _, _ = _with_webex(secrets, seen)
    assert await organisations.video(1) is None

    secrets.values["webex:1"] = {"client_id": "webex-client", "client_secret": "w-secret"}

    assert await organisations.video(1) is None
    assert seen == []


async def test_meetings_the_check_and_the_dispatcher_share_one_token_holder() -> None:
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections, webex = _with_webex(secrets, seen)
    await connections.save(1, OWN, NOW)
    await webex.save(1, WEBEX_APP, NOW)
    own = await organisations.own(1, WXCC)
    assert own is not None
    assert own.dispatcher is not None
    await own.dispatcher.read_task("t-1")

    video = await organisations.video(1)
    assert video is not None
    meeting = await _delete_through(video, seen)
    target = await organisations.service_app_target(1)
    assert target is not None
    await target.tokens.access_token()

    assert [str(r.url) for r in seen].count(OAUTH) == 1
    assert meeting.url.host == "webexapis.com"


async def test_the_check_uses_the_organisations_contact_center_also_before_it_can_sign_in() -> None:
    """A ``webex_cc`` record without a refresh token is still the side: never the installation."""
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections, webex = _with_webex(secrets, seen)
    assert await organisations.wxcc_side(1) is None
    await connections.save(
        1, ConnectionChange(WXCC, "https://api.wxcc-eu2.cisco.com", "client"), NOW
    )

    waiting = await organisations.wxcc_side(1)
    await connections.save(1, OWN, NOW)
    await webex.save(1, WEBEX_APP, NOW)
    ready = await organisations.wxcc_side(1)

    assert waiting is not None
    assert (waiting.wxcc_base_url, waiting.dispatcher) == (OWN.api_base_url, None)
    assert ready is not None
    assert ready.dispatcher is not None


@pytest.mark.parametrize("webex_app", ["complete", "incomplete", "none"])
async def test_the_overview_says_own_exactly_when_a_dispatcher_is_built(webex_app: str) -> None:
    """ADR 0131 point 12: ``contact_center_signs_in`` is the dispatcher's rule, on its views."""
    secrets, seen = FakeSecrets(), []  # type: list[httpx.Request]
    organisations, connections, webex = _with_webex(secrets, seen)
    host = "https://api.wxcc-eu2.cisco.com"
    await connections.save(1, ConnectionChange(WXCC, host, "own-client"), NOW)
    if webex_app == "complete":
        await webex.save(1, WEBEX_APP, NOW)
    elif webex_app == "incomplete":
        secrets.values["webex:1"] = {"client_id": "webex-client", "client_secret": "w-secret"}
    stored = await connections.get(1)
    assert stored is not None

    own = await organisations.own(1, WXCC)

    built = own is not None and own.dispatcher is not None
    assert built is contact_center_signs_in(stored, await webex.get(1))
