"""Operator commands: checks, webhook registration, listing, reset and delivery self-test."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import update

from app.adapters.db.engine import create_engine
from app.adapters.db.models import GroupRow
from app.adapters.db.reports import HEALTH_REPORT, REGISTRATIONS_REPORT
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.wxcc_config import PROJECT_ID
from app.cli import (
    _register_webhooks,
    _seed_closures,
    _seed_demonstration,
    _seed_gated_records,
    _webhooks_health,
    _webhooks_list,
    _webhooks_reset,
    _wxcc_check,
    _wxcc_config_check,
    _wxcc_sample_flow,
    main,
)
from app.config import Settings
from app.domain.authorization import Scope
from app.domain.instruction import INSTRUCTION_LOCALES, InstructionKind
from tests.fakes.tokens import ACCESS_TOKEN
from tests.support.database import migrated_database
from tests.support.reports import stored_report
from tests.support.seed_rows import seed_group

ORG = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def configured(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    return settings.model_copy(
        update={
            "database_url": migrated_database(tmp_path, monkeypatch, "cli"),
            "dev_settings_key_path": tmp_path / "dev-settings.key",
            "webex_client_id": "client",
            "webex_client_secret": SecretStr("client-secret"),
            "webex_refresh_token": SecretStr("refresh-token"),
            "webex_webhook_secret": SecretStr("webhook-secret"),
            "wxcc_api_base_url": "https://api.wxcc-eu1.cisco.com",
            "wxcc_webhook_secret": SecretStr("wxcc-secret"),
        }
    )


def _transport(seen: list[httpx.Request], wxcc_status: int) -> httpx.MockTransport:
    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/access_token":
            return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600})
        if request.url.host == "webexapis.com":
            return httpx.Response(200, json={"items": []})
        if request.method == "POST" and request.url.path == "/v2/subscriptions":
            return httpx.Response(201, json={"id": "subscription"})
        if request.method == "POST" and request.url.path == "/v2/tasks":
            return httpx.Response(400 if wxcc_status == 200 else wxcc_status)
        if request.method == "POST":
            return httpx.Response(404 if wxcc_status == 200 else wxcc_status)
        return httpx.Response(wxcc_status, json={"data": [], "meta": {"orgId": ORG}})

    return httpx.MockTransport(route)


async def test_wxcc_check_reports_todays_403s_and_fails(configured: Settings) -> None:
    seen: list[httpx.Request] = []

    report, passed = await _wxcc_check(configured, _transport(seen, 403))

    assert not passed
    assert "FAIL  GET /v2/subscriptions" in report
    assert "cjp:config_read" in report
    assert "OK    GET /meetings" in report
    assert ACCESS_TOKEN not in report
    assert "refresh-token" not in report


async def test_wxcc_check_passes_once_the_scopes_are_fixed(configured: Settings) -> None:
    report, passed = await _wxcc_check(configured, _transport([], 200))

    assert passed, report
    assert "FAIL" not in report


async def test_wxcc_check_without_a_service_app_does_nothing(settings: Settings) -> None:
    report, passed = await _wxcc_check(settings)

    assert not passed
    assert "WEBEX_CLIENT_ID" in report


async def test_register_webhooks_uses_the_webhook_base_url(configured: Settings) -> None:
    await _wired_group(configured)
    seen: list[httpx.Request] = []
    tunnel = configured.model_copy(
        update={
            "public_base_url": "http://127.0.0.1:8000",
            "webhook_base_url": "https://abc.trycloudflare.com",
        }
    )

    report = await _register_webhooks(tunnel, _transport(seen, 200))

    assert "meetings/started [host-demo@example.nl]: created" in report
    assert "wxcc subscription: created" in report
    targets = {
        r.content.decode()
        for r in seen
        if r.method == "POST" and r.url.path in ("/v1/webhooks", "/v2/subscriptions")
    }
    assert all("https://abc.trycloudflare.com/webhooks/" in t for t in targets)
    assert not any("127.0.0.1" in t for t in targets)


async def test_register_webhooks_refuses_a_plain_http_base(configured: Settings) -> None:
    report = await _register_webhooks(configured.model_copy(update={"webhook_base_url": None}))

    assert "WEBHOOK_BASE_URL (or PUBLIC_BASE_URL) must be https" in report


async def _wired_group(settings: Settings) -> None:
    engine = create_engine(settings.database_url)
    await seed_group(engine, slug="balie")
    async with engine.begin() as connection:
        await connection.execute(
            update(GroupRow).values(
                wxcc_channel="videoafspraak-prototype",
                wxcc_business_address="videoafspraak@example.video",
                video_host_email="host-demo@example.nl",
            )
        )
    await engine.dispose()


def _recorded_org(request: httpx.Request) -> httpx.Response:
    """The product owner's tenant on 2026-10-25: configuration only in eu2."""
    path = request.url.path
    if request.url.path == "/v1/access_token":
        return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600})
    if path == "/v2/subscriptions":
        return httpx.Response(200, json={"data": [], "meta": {"orgId": ORG}})
    if request.url.host != "api.wxcc-eu2.cisco.com":
        return httpx.Response(404, json={"error": {"reason": "No Organization was found"}})
    listings: dict[str, list[dict[str, Any]]] = {
        "channel": [{"id": "ch", "name": "videoafspraak-prototype", "channelType": "WORK_ITEM"}],
        "asset": [
            {
                "id": "as",
                "name": "videoafspraak-prototype",
                "channelId": "ch",
                "businessAddress": "videoafspraak@example.video",
                "dataSchema": [
                    {"fieldKey": "videoafspraak_Naam", "isRequired": True, "isViewable": True},
                    {
                        "fieldKey": "videoafspraak_MeetingURL",
                        "isRequired": True,
                        "isViewable": True,
                    },
                ],
            }
        ],
        "entry-point": [
            {
                "id": "ep",
                "name": "videoafspraak_prototype",
                "channelType": "WORK_ITEM",
                "channelAssetId": "as",
                "flowId": "fl",
                "active": True,
            }
        ],
        "contact-service-queue": [
            {"id": "q", "name": "videoafspraak_prototype", "channelType": "WORK_ITEM"}
        ],
    }
    if path == f"/{ORG}/project/{PROJECT_ID}/v2/flows/fl:export":
        return httpx.Response(200, json={"variables": [], "nodes": [], "edges": [], "q": "q"})
    kind = path.rsplit("/", 1)[-1]
    return httpx.Response(200, json={"data": listings.get(kind, []), "meta": {"totalPages": 1}})


async def test_wxcc_config_check_finds_the_region_and_the_schema_mismatch(
    configured: Settings,
) -> None:
    await _wired_group(configured)

    report, passed = await _wxcc_config_check(configured, httpx.MockTransport(_recorded_org))

    assert not passed
    assert "set WXCC_API_BASE_URL=https://api.wxcc-eu2.cisco.com" in report
    assert "OK    [balie] channel" in report
    assert "FAIL  [balie] asset schema" in report
    assert "videoafspraak_MeetingURL" in report
    assert "WARN  [balie] flow routing" in report
    assert ACCESS_TOKEN not in report


async def test_wxcc_config_check_without_wired_groups_does_nothing(configured: Settings) -> None:
    report, passed = await _wxcc_config_check(configured, httpx.MockTransport(_recorded_org))

    assert not passed
    assert "No group has a WxCC channel and business address" in report


async def test_wxcc_sample_flow_prints_a_flow_for_the_group(configured: Settings) -> None:
    await _wired_group(configured)

    report, ok = await _wxcc_sample_flow(configured, "balie", ["balie=ORG_balie_01"], None)

    flow = json.loads(report)
    assert ok
    assert flow["name"] == "openplanner_balie"
    activities = flow["process"]["activities"].values()
    queues = [
        a["properties"]["destination:name"]
        for a in activities
        if "destination:name" in a["properties"]
    ]
    assert queues == ["ORG_balie_01", "ORG_balie_01"]


async def test_wxcc_sample_flow_refuses_an_unknown_or_unwired_group(configured: Settings) -> None:
    engine = create_engine(configured.database_url)
    await seed_group(engine, slug="balie")
    await engine.dispose()

    assert await _wxcc_sample_flow(configured, "nope", [], None) == ("no group 'nope'\n", False)
    report, ok = await _wxcc_sample_flow(configured, "balie", [], None)
    assert not ok
    assert "no WxCC channel" in report


async def test_wxcc_sample_flow_refuses_a_queue_without_its_value(configured: Settings) -> None:
    await _wired_group(configured)

    report, ok = await _wxcc_sample_flow(configured, "balie", ["ORG_balie_01"], None)

    assert not ok
    assert "VALUE=QUEUE" in report


async def test_wxcc_check_reports_a_wrong_region(configured: Settings) -> None:
    report, passed = await _wxcc_check(configured, httpx.MockTransport(_recorded_org))

    assert not passed
    assert "FAIL  WxCC region" in report


TUNNEL = "https://issues-tvs-chronicle-exact.trycloudflare.com"


def _registrations(seen: list[httpx.Request]) -> httpx.MockTransport:
    """Webex and WxCC as on 2026-10-25: current, unfiltered and old-tunnel registrations."""
    hook = {"resource": "meetings", "event": "started", "secret": "s", "status": "active"}
    webhooks = [
        hook
        | {
            "id": "current",
            "targetUrl": f"{TUNNEL}/webhooks/webex",
            "filter": "hostEmail=host-demo@example.nl",
        },
        hook | {"id": "unfiltered", "targetUrl": f"{TUNNEL}/webhooks/webex"},
        hook
        | {
            "id": "old",
            "targetUrl": "https://old.trycloudflare.com/webhooks/webex",
            "filter": "hostEmail=host-demo@example.nl",
        },
    ]
    subscription = {
        "id": "sub",
        "destinationUrl": f"{TUNNEL}/webhooks/wxcc",
        "eventTypes": ["task:new", "task:connected", "task:ended", "task:failed"],
    }

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/access_token":
            return httpx.Response(
                200,
                json={
                    "access_token": ACCESS_TOKEN,
                    "expires_in": 3600,
                    "refresh_token": "rotated",
                    "refresh_token_expires_in": 7_776_000,
                },
            )
        if request.method == "DELETE":
            return httpx.Response(403 if request.url.path.endswith("unfiltered") else 204)
        if request.method == "POST":
            return httpx.Response(201, json={"id": "new"})
        if request.url.path == "/v1/webhooks":
            return httpx.Response(200, json={"items": webhooks})
        if request.url.path == "/v2/subscriptions":
            return httpx.Response(200, json={"data": [subscription]})
        return httpx.Response(404)

    return httpx.MockTransport(route)


@pytest.fixture
def tunnelled(configured: Settings) -> Settings:
    return configured.model_copy(update={"webhook_base_url": TUNNEL})


async def test_webhooks_list_classifies_and_stores_the_result(tunnelled: Settings) -> None:
    await _wired_group(tunnelled)

    report, ok = await _webhooks_list(tunnelled, _registrations([]))

    assert not ok
    assert "CURRENT  webex  meetings/started" in report
    assert "no hostEmail filter" in report
    assert "points at another address" in report
    assert "MISSING  webex meetings/ended [host-demo@example.nl]" in report
    assert ACCESS_TOKEN not in report
    stored = await stored_report(tunnelled.database_url, REGISTRATIONS_REPORT)
    assert stored is not None
    assert stored.body["base"] == TUNNEL
    assert len(stored.body["registrations"]) == 4


async def test_webhooks_reset_is_a_dry_run_without_yes(tunnelled: Settings) -> None:
    await _wired_group(tunnelled)
    seen: list[httpx.Request] = []

    report, ok = await _webhooks_reset(
        tunnelled, _registrations(seen), confirmed=False, reregister=True
    )

    assert ok
    assert not [r for r in seen if r.method in ("DELETE", "POST") and "webhooks" in r.url.path]
    assert "would delete webex meetings/started unfiltered" in report
    assert "would delete webex meetings/started old" in report
    assert "Dry run: nothing deleted. Run again with --yes" in report
    assert "only together with --yes" in report


async def test_webhooks_reset_with_yes_deletes_stale_and_reports_refusals(
    tunnelled: Settings,
) -> None:
    await _wired_group(tunnelled)
    seen: list[httpx.Request] = []

    report, ok = await _webhooks_reset(
        tunnelled, _registrations(seen), confirmed=True, reregister=True
    )

    assert not ok
    deleted = sorted(r.url.path for r in seen if r.method == "DELETE")
    assert deleted == ["/v1/webhooks/old", "/v1/webhooks/unfiltered"]
    assert "unfiltered: refused (rejected_403): Webex quirk" in report
    assert "deleted webex meetings/started old" in report
    assert "meetings/ended [host-demo@example.nl]: created" in report
    assert await stored_report(tunnelled.database_url, REGISTRATIONS_REPORT) is not None


async def test_webhooks_health_reports_tokens_and_deliveries(tunnelled: Settings) -> None:
    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "issues-tvs-chronicle-exact.trycloudflare.com":
            return httpx.Response(530)  # Cloudflare: the tunnel is down
        if request.url.path.startswith("/webhooks/"):
            return httpx.Response(404)  # the portal's name, which does not serve webhooks
        return _registrations([]).handle_request(request)

    report, ok = await _webhooks_health(tunnelled, httpx.MockTransport(route))

    assert not ok
    assert "OK    token refresh" in report
    assert "refresh token" in report
    assert "FAIL  POST /webhooks/webex (signed)" in report
    assert "proxy or tunnel error" in report
    assert ACCESS_TOKEN not in report
    assert "webhook-secret" not in report
    stored = await stored_report(tunnelled.database_url, HEALTH_REPORT)
    assert stored is not None
    # The webhook host is down (530); the portal's name, asked as well, refuses (404).
    assert {d["status"] for d in stored.body["deliveries"]} == {530, 404}
    assert "the portal's name does not serve /webhooks/*" in report


async def test_webhooks_health_warns_about_a_plain_http_base(configured: Settings) -> None:
    def route(request: httpx.Request) -> httpx.Response:
        if request.url.host == "testserver":
            return httpx.Response(401)
        return _registrations([]).handle_request(request)

    report, ok = await _webhooks_health(
        configured.model_copy(update={"public_base_url": "http://testserver"}),
        httpx.MockTransport(route),
    )

    assert not ok
    assert "FAIL  WEBHOOK_BASE_URL" in report


async def test_webhook_commands_without_a_service_app_do_nothing(settings: Settings) -> None:
    listed, list_ok = await _webhooks_list(settings)
    reset, reset_ok = await _webhooks_reset(settings, confirmed=True)

    assert not list_ok
    assert not reset_ok
    assert "WEBEX_CLIENT_ID" in listed
    assert "WEBEX_CLIENT_ID" in reset


def test_admin_map_prints_the_navigation_register(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["admin-map"]) == 0

    doc = Path(__file__).resolve().parents[1] / "docs" / "admin-map.md"
    assert capsys.readouterr().out == doc.read_text()


@pytest.fixture
def migrated(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    return settings.model_copy(
        update={"database_url": migrated_database(tmp_path, monkeypatch, "cli")}
    )


async def test_seed_closures_prints_the_example_pages_as_json(migrated: Settings) -> None:
    import json

    report, ok = await _seed_closures(migrated)

    paths = json.loads(report)
    assert ok
    assert paths["closed_group"] == "/g/demo-gesloten"
    assert paths["planned_closure"] == "/g/demo-gepland/closure"
    assert paths["suspended_booking"].startswith("/b/")
    assert paths["immediate_form"] == "/g/demo/direct?flow=documentcontrole"
    assert paths["alert_confirm"].startswith("/alerts/confirm/")
    assert paths["alert_stop"].startswith("/alerts/stop/")
    again, _ = await _seed_closures(migrated)  # a second run asks the same recipient anew
    assert json.loads(again)["alert_confirm"] != paths["alert_confirm"]
    # The test call of the call page's booking, through its emailed link (ADR 0136; e2e/pages.json).
    assert paths["test_call_page"].startswith("/b/")
    assert paths["test_call_page"].endswith("/test/go")
    # The e2e stack runs only this command: it carries the demonstration of ADR 0121 too (G06).
    engine = create_engine(migrated.database_url)
    try:
        async with SqlUnitOfWork(engine).read() as tx:
            demo = await tx.get_group("demo")
            assert demo is not None
            flows = await tx.list_service_flows(Scope(everything=True), demo.id)
            refs = await tx.instruction_refs("demo")
    finally:
        await engine.dispose()
    assert {"documentcontrole", "persoonlijk-gesprek", "samen-bespreken"} <= {f.code for f in flows}
    # ... and the instruction of the test call, so the page checks see it with its video (ADR 0136).
    assert len(refs) == len(INSTRUCTION_LOCALES) * len(InstructionKind)


async def test_seed_closures_refuses_production(settings: Settings) -> None:
    report, ok = await _seed_closures(settings.model_copy(update={"environment": "prod"}))

    assert not ok
    assert report == "seed-closures adds a made-up booking; it runs only outside production\n"


async def test_seed_demonstration_prints_the_immediate_form_and_runs_again(
    migrated: Settings,
) -> None:
    first = await _seed_demonstration(migrated)
    again = await _seed_demonstration(migrated)

    assert first == again
    assert first[1]
    assert first[0].endswith("/g/demo/direct?flow=documentcontrole\n")


async def test_seed_gated_records_reports_the_ids_and_refuses_production(
    migrated: Settings, settings: Settings
) -> None:
    report, ok = await _seed_gated_records(migrated)
    refused = await _seed_gated_records(settings.model_copy(update={"environment": "prod"}))

    assert ok
    assert set(json.loads(report)) == {
        "pool_booking",
        "started_request",
        "attempt_request",
        "immediate_request",
        "legacy_booking",
        "day",
    }
    assert refused == (
        "seed-gated-records bypasses the rollback gate; it runs only outside production\n",
        False,
    )


async def test_seed_demonstration_refuses_production(settings: Settings) -> None:
    report, ok = await _seed_demonstration(settings.model_copy(update={"environment": "prod"}))

    assert not ok
    assert report == "seed-demonstration writes example flows; it runs only outside production\n"


def test_client_pseudonym_prints_the_pseudonym_of_an_address(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.setenv("MANAGEMENT_TOKEN_KEY", "k" * 40)

    assert main(["client-pseudonym", "203.0.113.7"]) == 0
    first = capsys.readouterr().out.strip()
    assert main(["client-pseudonym", "not-an-address"]) == 1

    assert len(first) == 16
    assert "203.0.113.7" not in first


async def test_tls_check_stores_the_public_address_and_fails_on_a_finding(
    migrated: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    # ADR 0064: the test settings use http, so there is no certificate to check.
    from app.cli import _tls_check
    from app.domain.tls_check import CertificateStatus
    from tests.fakes.tls import FakeCertificateProbe

    report, ok = await _tls_check(migrated, probe=FakeCertificateProbe())

    assert not ok
    assert "finding     not_https" in report
    engine = create_engine(migrated.database_url)
    try:
        stored = await CertificateStatus(SqlUnitOfWork(engine)).latest()
    finally:
        await engine.dispose()
    assert stored is not None
    assert stored.host == "127.0.0.1"


async def test_address_check_stores_the_round_trip_and_fails_on_a_finding(
    migrated: Settings,
) -> None:
    # ADR 0086: the installer and the go-live checklist call this; exit 1 on a finding.
    from app.cli import _address_check
    from app.domain.address_check import AddressStatus
    from app.domain.public_address import AddressKind
    from tests.fakes.instance import FakeInstanceProbe

    report, ok = await _address_check(migrated, FakeInstanceProbe())

    assert not ok
    assert report.startswith("public   http://127.0.0.1:8000  unreachable (unreachable)")
    engine = create_engine(migrated.database_url)
    try:
        stored = await AddressStatus(SqlUnitOfWork(engine)).latest()
    finally:
        await engine.dispose()
    assert stored[AddressKind.PUBLIC].url == "http://127.0.0.1:8000"


async def test_address_check_trusts_the_ca_file_it_is_given(tmp_path: Path) -> None:
    # ADR 0086 step 2: scripts/check-proxy.sh runs the round trip against its test CA.
    from app.cli import _probe_trusting
    from tests.support.certificates import self_signed

    assert _probe_trusting(None) is None
    certificate, _key = self_signed(tmp_path)
    probe = _probe_trusting(str(certificate))

    assert probe is not None
    reply = await probe.probe("https://127.0.0.1:1", "nonce")  # nothing listens: not a TLS error
    assert reply.answer is None
    assert reply.error == "unreachable"


async def test_address_check_reports_a_switched_off_probe_instead_of_ok(
    migrated: Settings,
) -> None:
    from app.cli import _address_check
    from tests.fakes.instance import FakeInstanceProbe

    probe = FakeInstanceProbe()
    off = migrated.model_copy(update={"public_address_check_enabled": False})

    report, ok = await _address_check(off, probe)

    assert report.startswith("not checked: PUBLIC_ADDRESS_CHECK_ENABLED is false")
    assert ok
    assert probe.asked == []


async def test_tls_check_of_another_host_reports_the_certificate_and_stores_nothing(
    migrated: Settings,
) -> None:
    from datetime import UTC, datetime, timedelta

    from app.cli import _tls_check
    from app.domain.tls import Certificate, ProbeResult, Trust
    from app.domain.tls_check import CertificateStatus
    from tests.fakes.tls import FakeCertificateProbe

    now = datetime.now(UTC)
    probe = FakeCertificateProbe(
        ProbeResult(
            Certificate(
                "booking.test",
                "Pebble Intermediate CA",
                now - timedelta(days=1),
                now + timedelta(days=5),
                ("booking.test",),
            ),
            Trust.UNTRUSTED,
        )
    )

    report, ok = await _tls_check(migrated, "booking.test", 8443, probe=probe)

    assert not ok
    assert probe.asked == [("booking.test", 8443)]
    assert "finding     untrusted" in report
    assert "issuer      Pebble Intermediate CA" in report
    assert "(4 days)" in report
    engine = create_engine(migrated.database_url)
    try:
        assert await CertificateStatus(SqlUnitOfWork(engine)).latest() is None
    finally:
        await engine.dispose()


async def test_purge_overdue_counts_per_group_and_purges(migrated: Settings) -> None:
    from app.cli import _purge_overdue
    from app.domain.services import BookingService
    from tests.fakes.clock import FixedClock
    from tests.support.domain import NOW, SLOT_0900, TEST_TOKEN_KEY, book
    from tests.support.seed_rows import seed_group

    engine = create_engine(migrated.database_url)
    try:
        await seed_group(engine, slug="balie")
        await book(
            BookingService(
                SqlUnitOfWork(engine), FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0
            ),
            SLOT_0900,
        )
    finally:
        await engine.dispose()

    dry, dry_ok = await _purge_overdue(migrated, dry_run=True)
    real, real_ok = await _purge_overdue(migrated)
    again, _ = await _purge_overdue(migrated)

    assert dry_ok
    assert dry == "balie: 1 overdue\n1 bookings overdue (1 for over 48 hours)\n"
    assert real_ok
    assert real.endswith("purged 1 of 1 overdue bookings (0 failed, 1 were over 48 hours)\n")
    assert again.startswith("purged 0 of 0")


def test_flow_check_without_its_settings_says_what_is_missing(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("app.cli.Settings", lambda: settings)

    assert main(["flow-check"]) == 2
    assert "needs --group, --email and --mail-url" in capsys.readouterr().out


def test_flow_check_prints_one_line_of_codes_and_fails_with_the_step(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("app.cli.Settings", lambda: settings)
    from app.domain.flow_check import FlowReport, FlowStep

    async def run(target: object) -> FlowReport:
        assert target.group == "acme-test"  # type: ignore[attr-defined]
        return FlowReport((FlowStep.SLOT,), FlowStep.BOOK, "video_unavailable")

    monkeypatch.setattr("app.cli_flow_check.run_flow", run)

    code = main(
        ["flow-check", "--group", "acme-test", "--email", "a@example.org", "--mail-url", "http://m"]
    )

    assert code == 1
    assert capsys.readouterr().out == "failed book video_unavailable after=slot\n"


@pytest.mark.parametrize(("flag", "expected"), [([], False), (["--expect-launch-app"], True)])
def test_flow_check_expects_the_browser_join_only_when_asked(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flag: list[str],
    expected: bool,
) -> None:
    from app.domain.flow_check import FlowReport

    settings = settings.model_copy(
        update={
            "flow_check_group": "acme-test",
            "flow_check_email": "a@example.org",
            "flow_check_mail_url": "http://m",
        }
    )
    monkeypatch.setattr("app.cli.Settings", lambda: settings)
    seen: list[bool] = []

    async def run(target: object) -> FlowReport:
        seen.append(target.expect_launch_app)  # type: ignore[attr-defined]
        return FlowReport()

    monkeypatch.setattr("app.cli_flow_check.run_flow", run)

    main(["flow-check", *flag])
    capsys.readouterr()

    assert seen == [expected]
