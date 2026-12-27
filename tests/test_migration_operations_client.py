"""Migration 0136 (ADR 0159): an API client may belong to no organisation.

Upgrading keeps every client; downgrading removes the one without an organisation, with its
tokens, and leaves the others.
"""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from tests.support.database import start_at

CLIENT = (
    "INSERT INTO api_clients (id, client_id, name, organisation_id, scopes, networks, enabled,"
    " secret_hash, secret_expires_at, created_at)"
    " VALUES (?, ?, 'Bot', ?, 'availability:read', '', 1, 'h', '2027-01-01', '2026-01-01')"
)
TOKEN = (
    "INSERT INTO api_access_tokens (token_hash, client_pk, scopes, issued_at, expires_at)"
    " VALUES (?, ?, 'availability:read', '2026-01-01', '2026-01-02')"
)


@pytest.fixture
def database(alembic_config: Config, tmp_path: Path) -> Path:
    """Return a database at 0135 with an organisation, a client and its token."""
    start_at(alembic_config, "0135")
    path = tmp_path / "migrate.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "INSERT INTO organisations (id, name, slug, idp_key) VALUES (1, 'Org', 'org', 'org')"
        )
        connection.execute(CLIENT, (1, "opc_bot", 1))
        connection.execute(TOKEN, ("t1", 1))
        connection.commit()
    return path


def _rows(path: Path, query: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(query).fetchall()


def test_up_and_down_keep_the_clients_of_an_organisation(
    alembic_config: Config, database: Path
) -> None:
    command.upgrade(alembic_config, "0136")
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(CLIENT, (2, "opc_installation-operations", None))
        connection.execute(TOKEN, ("t2", 2))
        connection.commit()

    command.downgrade(alembic_config, "0135")

    assert _rows(database, "SELECT client_id, organisation_id FROM api_clients") == [("opc_bot", 1)]
    assert _rows(database, "SELECT token_hash FROM api_access_tokens") == [("t1",)]
    with closing(sqlite3.connect(database)) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(CLIENT, (3, "opc_none", None))
