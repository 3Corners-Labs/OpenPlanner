"""``python -m app.cli config`` on the host: the configuration document (ADR 0099)."""

import asyncio
import json
import stat
from pathlib import Path

import pytest

from app.adapters.db.engine import create_engine
from app.adapters.db.seed import seed_demo
from app.cli import main
from tests.support.database import migrated_database

PASSPHRASE = "a passphrase of sixteen chars"  # noqa: S105 - a test passphrase


@pytest.fixture
def passphrase_file(tmp_path: Path) -> Path:
    path = tmp_path / "passphrase"
    path.write_text(PASSPHRASE + "\n")
    return path


async def _seed(url: str) -> None:
    engine = create_engine(url)
    try:
        await seed_demo(engine)
    finally:
        await engine.dispose()


@pytest.fixture
def seeded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A migrated, seeded database as ``DATABASE_URL``, with a development settings key."""
    url = migrated_database(tmp_path, monkeypatch, "cli-config")
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.setenv("DEV_SETTINGS_KEY_PATH", str(tmp_path / "dev-settings.key"))
    monkeypatch.setenv(
        "OIDC_DISCOVERY_URL", "http://keycloak:8080/realms/x/.well-known/openid-configuration"
    )
    monkeypatch.setenv("OIDC_CLIENT_SECRET", "dev-only-secret-value")
    asyncio.run(_seed(url))
    return url


def test_export_writes_the_json_document_only(
    seeded: str,
    passphrase_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    document = tmp_path / "config.json"

    assert main(["config", "export", str(document), "--no-secrets"]) == 0

    assert stat.S_IMODE(document.stat().st_mode) == 0o600
    assert json.loads(document.read_text())["format"] == "openplanner.config/v1"
    with pytest.raises(SystemExit):  # the SQLite package is no longer written
        main(["config", "export", str(tmp_path / "x.sqlite"), "--format", "sqlite"])


@pytest.mark.parametrize("action", ["show", "env", "import"])
def test_the_commands_of_the_old_package_are_gone(
    action: str, passphrase_file: Path, tmp_path: Path
) -> None:
    """ADR 0099 step 5: ``config show|env|import`` read a SQLite package and no longer exist."""
    with pytest.raises(SystemExit):
        main(
            [
                "config",
                action,
                str(tmp_path / "config.sqlite"),
                "--passphrase-file",
                str(passphrase_file),
            ]
        )


def test_a_short_passphrase_for_sealed_secrets_writes_nothing(
    seeded: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    short = tmp_path / "short"
    short.write_text("short\n")
    document = tmp_path / "config.json"

    assert main(["config", "export", str(document), "--passphrase-file", str(short)]) == 2

    assert not document.exists()
    assert "Refused (configuration_passphrase_short)." in capsys.readouterr().out
