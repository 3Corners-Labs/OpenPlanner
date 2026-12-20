"""``webhooks-reset --organisation``: one organisation's own Webex addresses, nothing else."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import update

from app.adapters.db.engine import create_engine
from app.adapters.db.models import GroupRow
from app.adapters.integrations import webex_connections
from app.cli import _organisation_webhooks_reset, main
from app.config import Settings
from app.domain.webex_connection import WebexConnectionChange
from tests.fakes.clock import FixedClock
from tests.support.database import migrated_database
from tests.support.domain import NOW
from tests.support.seed_rows import seed_group

BASE = "https://op.voorbeeld.nl"
OWN = f"{BASE}/webhooks/webex/org-balie"
INSTALLATION = f"{BASE}/webhooks/webex"
HOST = "host@voorbeeld.nl"


@pytest.fixture
def configured(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Settings of a migrated database, a settings key and a public webhook address."""
    return settings.model_copy(
        update={
            "database_url": migrated_database(tmp_path, monkeypatch, "cli-org"),
            "dev_settings_key_path": tmp_path / "dev-settings.key",
            "webhook_base_url": BASE,
        }
    )


async def _connected(settings: Settings) -> Settings:
    """Add one organisation with a video group and its own complete Webex connection."""
    engine = create_engine(settings.database_url)
    await seed_group(engine, slug="balie")
    async with engine.begin() as connection:
        await connection.execute(update(GroupRow).values(video_host_email=HOST))
    connections = webex_connections(engine, settings)
    assert connections is not None
    await connections.save(
        1, WebexConnectionChange("client", None, "secret", "refresh"), FixedClock(NOW).now()
    )
    await engine.dispose()
    return settings


def _webex(seen: list[httpx.Request]) -> httpx.MockTransport:
    hooks: list[dict[str, Any]] = [
        {"id": "own-stale", "resource": "meetings", "event": "started", "targetUrl": OWN},
        {"id": "inst-stale", "resource": "meetings", "event": "started", "targetUrl": INSTALLATION},
    ]

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/access_token"):
            return httpx.Response(200, json={"access_token": "own", "expires_in": 3600})
        if request.method == "GET" and request.url.path == "/v1/webhooks":
            return httpx.Response(200, json={"items": hooks})
        return httpx.Response(204)

    return httpx.MockTransport(answer)


async def test_a_dry_run_names_the_stale_webhook_of_the_organisation_only(
    configured: Settings,
) -> None:
    organisation = await _connected(configured)
    seen: list[httpx.Request] = []

    report, ok = await _organisation_webhooks_reset(
        organisation, "org-balie", _webex(seen), confirmed=False
    )

    assert ok
    assert "own-stale" in report
    assert "inst-stale" not in report
    assert "Dry run: nothing deleted" in report
    assert not [r for r in seen if r.method == "DELETE"]


async def test_with_yes_it_deletes_only_what_is_stale_at_its_own_address(
    configured: Settings,
) -> None:
    organisation = await _connected(configured)
    seen: list[httpx.Request] = []

    report, ok = await _organisation_webhooks_reset(
        organisation, "org-balie", _webex(seen), confirmed=True
    )

    assert ok
    assert [r.url.path for r in seen if r.method == "DELETE"] == ["/v1/webhooks/own-stale"]
    assert "deleted webex" in report


async def test_an_unknown_organisation_or_one_without_a_connection_does_nothing(
    configured: Settings,
) -> None:
    organisation = await _connected(configured)
    seen: list[httpx.Request] = []

    unknown, unknown_ok = await _organisation_webhooks_reset(
        organisation, "nergens", _webex(seen), confirmed=True
    )
    engine = create_engine(organisation.database_url)
    connections = webex_connections(engine, organisation)
    assert connections is not None
    await connections.delete(1)
    await engine.dispose()
    gone, gone_ok = await _organisation_webhooks_reset(
        organisation, "org-balie", _webex(seen), confirmed=True
    )

    assert not unknown_ok
    assert "No organisation nergens" in unknown
    assert not gone_ok
    assert "no complete Webex connection" in gone
    assert not [r for r in seen if r.method == "DELETE"]


def test_the_command_takes_the_organisation_option(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["webhooks-reset", "--help"])

    assert "--organisation" in capsys.readouterr().out
