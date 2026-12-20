"""The PostgreSQL engine's arguments, without a server (ADR 0141 points 3 and 10)."""

import ssl
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import app.adapters.db.engine as module
from app.adapters.db.engine import (
    KEEPALIVE_SETTINGS,
    DatabaseLimits,
    create_engine,
    database_limits,
    set_database_limits,
)
from app.config import Settings

REMOTE = "postgresql+asyncpg://openplanner:pw@db.example.nl/openplanner"
LOCAL = "postgresql+asyncpg://openplanner:pw@127.0.0.1/openplanner"


@pytest.fixture
def built(monkeypatch: pytest.MonkeyPatch) -> Callable[..., dict[str, Any]]:
    """Build an engine and return the arguments the pool and the driver were given."""

    def build(url: str, **options: Any) -> dict[str, Any]:
        captured: dict[str, Any] = {}
        original = module.create_async_engine

        def record(target: Any, **kwargs: Any) -> AsyncEngine:
            captured.update(kwargs)
            return original(target, **kwargs)

        monkeypatch.setattr(module, "create_async_engine", record)
        create_engine(url, **options)
        return captured

    return build


def test_a_local_host_needs_no_tls_and_the_pool_is_bounded(
    built: Callable[..., dict[str, Any]],
) -> None:
    arguments = built(LOCAL, pool_size=3)

    assert "ssl" not in arguments["connect_args"]
    assert arguments["pool_size"] == 3
    assert arguments["max_overflow"] == 0
    assert arguments["isolation_level"] == "READ COMMITTED"
    settings = arguments["connect_args"]["server_settings"]
    assert {name: settings[name] for name in KEEPALIVE_SETTINGS} == KEEPALIVE_SETTINGS
    assert settings["statement_timeout"] == str(database_limits().statement_timeout_s * 1000)


def test_a_remote_host_is_reached_over_tls_with_the_certificate_and_name_checked(
    built: Callable[..., dict[str, Any]],
) -> None:
    context = built(REMOTE)["connect_args"]["ssl"]

    assert isinstance(context, ssl.SSLContext)
    assert context.verify_mode is ssl.CERT_REQUIRED
    assert context.check_hostname is True
    assert context.minimum_version >= ssl.TLSVersion.TLSv1_2


def test_a_root_certificate_that_is_not_a_certificate_is_refused(
    built: Callable[..., dict[str, Any]], tmp_path: Path
) -> None:
    not_a_certificate = tmp_path / "ca.pem"
    not_a_certificate.write_text("not a certificate")

    with pytest.raises(ssl.SSLError):
        built(REMOTE, ssl_root_cert=not_a_certificate)


def test_the_limits_follow_the_settings(settings: Settings) -> None:
    try:
        set_database_limits(
            settings.model_copy(
                update={
                    "database_lock_timeout_ms": 1500,
                    "database_statement_timeout_s": 7,
                    "database_idle_in_transaction_timeout_s": 15,
                }
            )
        )
        assert database_limits() == DatabaseLimits(1500, 7, 15)
    finally:
        set_database_limits(settings)
