"""``webhooks-list --organisation`` and ``webhooks-reset --organisation`` (ADR 0131 point 8)."""

import argparse
from pathlib import Path

import httpx
import pytest
from sqlalchemy import update

from app.adapters import integrations
from app.adapters.db.engine import create_engine
from app.adapters.db.models import GroupRow
from app.adapters.db.reports import REGISTRATIONS_REPORT, ReportStore, organisation_report
from app.adapters.integrations import sealed_store
from app.adapters.webex_connections import SealedWebexConnections
from app.cli import _organisation_webhooks
from app.cli_webhooks import NO_KEY
from app.config import Settings
from app.domain.webex_connection import WebexConnectionChange
from tests.fakes.tokens import ACCESS_TOKEN
from tests.support.database import migrated_database
from tests.support.domain import NOW
from tests.support.reports import stored_report
from tests.support.seed_rows import seed_group

BASE = "https://op.voorbeeld.nl"
SLUG = "org-balie"
HOST = "host@voorbeeld.nl"


@pytest.fixture
def keyed(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    return settings.model_copy(
        update={
            "database_url": migrated_database(tmp_path, monkeypatch, "cli-webhooks"),
            "dev_settings_key_path": tmp_path / "dev-settings.key",
            "webhook_base_url": BASE,
        }
    )


async def _connected(settings: Settings) -> int:
    """Seed the organisation with a group on video and save its own Webex connection."""
    engine = create_engine(settings.database_url)
    try:
        await seed_group(engine, slug="balie")
        async with engine.begin() as connection:
            await connection.execute(update(GroupRow).values(video_host_email=HOST))
        store = sealed_store(engine, settings)
        assert store is not None
        change = WebexConnectionChange("client", client_secret="s", refresh_token="r")
        await SealedWebexConnections(store, ReportStore(engine)).save(1, change, NOW)
    finally:
        await engine.dispose()
    return 1


def _hook(hook_id: str, target: str, host: str = HOST) -> dict[str, str]:
    return {
        "id": hook_id,
        "name": "OpenPlanner meetings started",
        "targetUrl": target,
        "resource": "meetings",
        "event": "started",
        "filter": f"hostEmail={host}",
        "status": "active",
    }


def _webex(seen: list[httpx.Request]) -> httpx.MockTransport:
    """Its own registration, one for a host it no longer has, and two at other addresses."""
    hooks = [
        _hook("own", f"{BASE}/webhooks/webex/{SLUG}"),
        _hook("gone-host", f"{BASE}/webhooks/webex/{SLUG}", "weg@voorbeeld.nl"),
        _hook("other-org", f"{BASE}/webhooks/webex/andere"),
        _hook("installation", f"{BASE}/webhooks/webex"),
    ]

    def route(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": ACCESS_TOKEN, "expires_in": 3600})
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"items": hooks})

    return httpx.MockTransport(route)


def _args(command: str, *, yes: bool = False, reregister: bool = False) -> argparse.Namespace:
    return argparse.Namespace(command=command, organisation=SLUG, yes=yes, reregister=reregister)


async def test_the_list_compares_with_its_own_address_and_stores_its_report(
    keyed: Settings,
) -> None:
    organisation_id = await _connected(keyed)

    report, ok = await _organisation_webhooks(keyed, _args("webhooks-list"), _webex([]))

    assert not ok  # a stale one and missing events
    assert f"compared with {BASE}/webhooks/webex/{SLUG}" in report
    assert f"{BASE}/webhooks/webex/andere" in report  # another address, shown in full
    assert ACCESS_TOKEN not in report
    name = organisation_report(REGISTRATIONS_REPORT, organisation_id)
    assert await stored_report(keyed.database_url, name) is not None
    assert await stored_report(keyed.database_url, REGISTRATIONS_REPORT) is None


async def test_the_reset_deletes_only_what_is_stale_at_its_own_address(keyed: Settings) -> None:
    await _connected(keyed)
    dry: list[httpx.Request] = []
    seen: list[httpx.Request] = []

    dry_report, _ = await _organisation_webhooks(keyed, _args("webhooks-reset"), _webex(dry))
    report, ok = await _organisation_webhooks(
        keyed, _args("webhooks-reset", yes=True), _webex(seen)
    )

    assert not [r for r in dry if r.method == "DELETE"]
    assert "Dry run: nothing deleted" in dry_report
    assert ok, report
    assert [r.url.path for r in seen if r.method == "DELETE"] == ["/v1/webhooks/gone-host"]


async def test_the_reset_never_deletes_the_webhooks_of_the_trial_account(keyed: Settings) -> None:
    """The organisation's trial account is a host too (ADR 0164): its webhooks are not stale."""
    await _connected(keyed)
    trial = keyed.model_copy(update={"trial_call_host_email": "weg@voorbeeld.nl"})
    seen: list[httpx.Request] = []

    await _organisation_webhooks(trial, _args("webhooks-reset", yes=True), _webex(seen))

    assert not [r for r in seen if r.method == "DELETE"]


async def test_a_listing_refused_after_the_reset_fails_the_reset(keyed: Settings) -> None:
    await _connected(keyed)
    listings: list[httpx.Request] = []
    webex = _webex([])

    def route(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/v1/webhooks":
            listings.append(request)
            if len(listings) > 1:
                return httpx.Response(503)
        return webex.handle_request(request)

    report, ok = await _organisation_webhooks(
        keyed, _args("webhooks-reset", yes=True), httpx.MockTransport(route)
    )

    assert len(listings) == 2
    assert not ok
    assert "listing after the reset: refused" in report


async def test_reregister_belongs_to_the_installation(keyed: Settings) -> None:
    seen: list[httpx.Request] = []

    report, ok = await _organisation_webhooks(
        keyed, _args("webhooks-reset", yes=True, reregister=True), _webex(seen)
    )

    assert not ok
    assert "--reregister is for the installation" in report
    assert seen == []


async def test_without_a_connection_an_organisation_or_a_key_nothing_happens(
    keyed: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = create_engine(keyed.database_url)
    await seed_group(engine, slug="balie")
    await engine.dispose()

    unconnected, _ = await _organisation_webhooks(keyed, _args("webhooks-list"), _webex([]))
    unknown, _ = await _organisation_webhooks(
        keyed, argparse.Namespace(command="webhooks-list", organisation="nergens"), _webex([])
    )

    def no_key(settings: Settings) -> None:
        raise RuntimeError("SETTINGS_ENCRYPTION_KEY")

    monkeypatch.setattr(integrations, "installation_box", no_key)
    keyless, _ = await _organisation_webhooks(keyed, _args("webhooks-list"), _webex([]))

    assert "has no Webex or contact-center connection of its own" in unconnected
    assert "No organisation 'nergens'" in unknown
    assert keyless == NO_KEY
