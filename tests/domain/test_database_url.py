"""The database URL: its backend, its host, and the form that hides the password."""

import pytest

from app.domain.database_url import (
    POSTGRESQL,
    SQLITE,
    DatabaseUrl,
    dialect,
    is_local,
    masked,
    tls_parameters,
)

REMOTE = "postgresql+asyncpg://openplanner:s3cret@db.example.nl:5432/openplanner"


def test_the_backend_is_the_scheme_without_its_driver() -> None:
    assert dialect(REMOTE) == POSTGRESQL
    assert dialect("sqlite+aiosqlite:///data/booking.db") == SQLITE


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://u:p@localhost/db",
        "postgresql+asyncpg://u:p@127.0.0.1:5432/db",
        "postgresql+asyncpg://u:p@[::1]/db",
        "postgresql+asyncpg://u@/db?host=/var/run/postgresql",
    ],
)
def test_a_database_on_this_machine_is_local(url: str) -> None:
    assert is_local(url)


def test_a_database_on_another_host_is_not_local() -> None:
    assert not is_local(REMOTE)


def test_the_password_is_hidden_and_nothing_else_changes() -> None:
    assert masked(REMOTE) == "postgresql+asyncpg://openplanner:***@db.example.nl:5432/openplanner"
    assert masked("sqlite+aiosqlite:///data/booking.db") == "sqlite+aiosqlite:///data/booking.db"
    assert (
        masked("postgresql+asyncpg://u:p@[::1]:5433/db")
        == "postgresql+asyncpg://u:***@[::1]:5433/db"
    )


def test_a_url_shows_no_password_in_its_repr() -> None:
    url = DatabaseUrl(REMOTE)
    assert "s3cret" not in repr(url)
    assert "s3cret" not in f"{[url]}"
    assert str(url) == REMOTE  # the engine reads the real value


def test_the_url_may_not_choose_tls_for_itself() -> None:
    assert tls_parameters(REMOTE + "?ssl=disable&application_name=x") == ["ssl"]
    assert tls_parameters(REMOTE + "?sslmode=require") == ["sslmode"]
    assert tls_parameters(REMOTE) == []


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://u:p@localhost:5432,db.example.nl:5432/db",
        "postgresql+asyncpg://u:p@127.0.0.1/db?host=db.example.nl",
        "postgresql+asyncpg://u:p@[::1]:5432,[2001:db8::1]:5432/db",
    ],
)
def test_a_second_remote_host_makes_the_database_not_local(url: str) -> None:
    assert not is_local(url)


def test_an_ipv6_loopback_with_a_port_is_local() -> None:
    assert is_local("postgresql+asyncpg://u:p@[::1]:5432/db")


def test_a_password_in_a_url_with_several_hosts_is_masked() -> None:
    url = "postgresql+asyncpg://u:pw@h1:5432,h2:5432/db"

    assert "pw" not in masked(url)
    assert "pw" not in repr(DatabaseUrl(url))
    assert "h1:5432,h2:5432" in masked(url)


def test_a_password_in_the_query_is_masked() -> None:
    url = "postgresql+asyncpg://u@h/db?password=secret&application_name=x"

    assert "secret" not in repr(DatabaseUrl(url))
    assert "application_name=x" in masked(url)


def test_a_percent_encoded_password_key_in_the_query_is_masked() -> None:
    url = "postgresql+asyncpg://u@h/db?%70assword=secret"

    assert "secret" not in repr(DatabaseUrl(url))
