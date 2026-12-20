"""``DATABASE_URL`` is a secret, and PostgreSQL is refused in production for now (ADR 0143)."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.adapters.db.backup import database_backup
from app.cli import main
from app.config import FILE_SECRETS, Settings
from app.domain.database_url import DatabaseUrl
from tests.support.settings import settings_for

PASSWORD = "p4ssw0rd-of-the-database"
URL = f"postgresql+asyncpg://openplanner:{PASSWORD}@db.example.nl/openplanner"


def test_the_url_can_come_from_a_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    secret = tmp_path / "database_url"
    secret.write_text(URL + "\n")
    secret.chmod(0o400)
    monkeypatch.setenv("DATABASE_URL_FILE", str(secret))
    monkeypatch.setenv("ENVIRONMENT", "dev")

    assert "database_url" in FILE_SECRETS
    assert str(Settings().database_url) == URL


def test_a_dump_of_the_settings_shows_no_password(settings: Settings) -> None:
    configured = settings.model_copy(update={"database_url": DatabaseUrl(URL)})

    assert PASSWORD not in repr(configured)
    assert PASSWORD not in str(configured)


def test_the_url_may_not_switch_tls_off() -> None:
    with pytest.raises(ValidationError, match="ssl options"):
        Settings(database_url=URL + "?ssl=disable")


def test_production_refuses_postgresql_until_the_backup_is_built(settings: Settings) -> None:
    problems = settings.model_copy(
        update={"environment": "prod", "database_url": DatabaseUrl(URL)}
    ).production_problems()

    assert "database_postgresql" in {problem.code for problem in problems}


def test_a_test_installation_may_use_postgresql(tmp_path: Path) -> None:
    configured = settings_for(tmp_path).model_copy(update={"database_url": DatabaseUrl(URL)})

    assert "database_postgresql" in {p.code for p in configured.production_problems()}
    assert configured.environment == "test"


def test_rekey_refuses_a_postgresql_database_and_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.setenv("SETTINGS_ENCRYPTION_KEY", "k" * 40)
    monkeypatch.setenv("DATABASE_URL", URL)

    assert main(["rekey"]) == 1

    shown = capsys.readouterr().out
    assert "PostgreSQL" in shown
    assert PASSWORD not in shown


def test_the_application_makes_no_backup_of_a_postgresql_database() -> None:
    with pytest.raises(ValueError, match="database service"):
        database_backup(URL)
