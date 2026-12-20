"""Async SQLAlchemy engine factory and database reachability probe.

SQLite in WAL mode is the default; PostgreSQL is the external database for installations that need
it (ADR 0141): ``postgresql+asyncpg:`` URLs get a bounded pool, ``READ COMMITTED``, keepalives and
server-side limits, and TLS with the host name checked for any host but this machine. The write
lock of PostgreSQL is taken in ``app.adapters.db.uow``, not here. The Python driver's implicit
transaction handling is switched off so that we emit ``BEGIN`` ourselves: a plain ``BEGIN``
for reads and ``BEGIN IMMEDIATE`` for booking transactions, selected per connection with the
``sqlite_begin`` execution option (see ``app.adapters.db.uow``). A new database is created in
incremental auto-vacuum mode, so pages freed by pruning can go back to the disk (ADR 0040,
``app.adapters.db.maintenance``). ``secure_delete`` is on for every connection, so purged
personal data is overwritten in the database file and not merely marked free. Every engine hides
bound parameters (``hide_parameters``), so a failing insert of a booking leaves no name or
address in the exception text (ASVS V16.2.5). This factory is the only one: the web process, the
worker, the CLI and Alembic all use it.
A statement slower than ``set_slow_query_ms`` leaves a
``sql.slow`` trace line with its kind and first table, never its text (ADR 0085 point 9).
"""

import ssl
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from time import perf_counter
from typing import Any, Literal, Protocol

import structlog
from sqlalchemy import Connection, event, make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.domain.database_url import POSTGRESQL, SQLITE, dialect, is_local
from app.logging import tracer

SQLITE_BUSY_TIMEOUT_MS = 5000
"""How long a SQLite writer waits for a lock before failing (milliseconds)."""

POOL_SIZE = 10
"""Connections a PostgreSQL pool keeps (``DATABASE_POOL_SIZE``)."""

CONNECT_TIMEOUT_SECONDS = 10
"""How long a new PostgreSQL connection may take to open."""

KEEPALIVE_SETTINGS = {
    "tcp_keepalives_idle": "30",
    "tcp_keepalives_interval": "10",
    "tcp_keepalives_count": "3",
}
"""Server-side TCP keepalives: a peer that vanished is noticed in about a minute, its
transaction ends and so does its hold on the write lock (ADR 0141 point 3). Fixed on purpose."""

BEGIN_MODE_OPTION = "sqlite_begin"
"""Execution option that selects the ``BEGIN`` variant of the next transaction."""

LOCK_WAIT_INFO = "openplanner_lock_wait"
"""Key under which a connection keeps how long its last ``BEGIN IMMEDIATE`` waited (seconds)."""

BeginMode = Literal["DEFERRED", "IMMEDIATE"]

log = structlog.get_logger()

_SLOW_QUERY_MS: list[int] = [200]
"""Threshold of ``sql.slow`` (``SQL_SLOW_MS``, class C); a list so it can change live."""

_STARTED = "openplanner_started"
"""Key under which the start of a statement is kept on its execution context."""


@dataclass(frozen=True)
class DatabaseLimits:
    """The three limits of ADR 0141 point 3 (``DATABASE_*_TIMEOUT*``, class C).

    Attributes:
        lock_timeout_ms: How long a writer waits for the write lock.
        statement_timeout_s: PostgreSQL ends a statement running longer than this.
        idle_in_transaction_timeout_s: PostgreSQL ends a transaction idle for this long.
    """

    lock_timeout_ms: int = SQLITE_BUSY_TIMEOUT_MS
    statement_timeout_s: int = 30
    idle_in_transaction_timeout_s: int = 60


_LIMITS: list[DatabaseLimits] = [DatabaseLimits()]
"""The limits in force; a list so a settings refresh can change them live."""


class DatabaseSettings(Protocol):
    """What ``engine_for`` reads from the settings (kept apart from ``Settings`` on purpose)."""

    @property
    def database_url(self) -> str:
        """The database URL."""
        ...

    @property
    def database_ssl_root_cert(self) -> Path | None:
        """The CA file for a PostgreSQL host, or ``None``."""
        ...

    @property
    def database_pool_size(self) -> int:
        """Connections a PostgreSQL pool keeps."""
        ...

    @property
    def database_lock_timeout_ms(self) -> int:
        """The write-lock wait."""
        ...

    @property
    def database_statement_timeout_s(self) -> int:
        """The PostgreSQL statement limit."""
        ...

    @property
    def database_idle_in_transaction_timeout_s(self) -> int:
        """The PostgreSQL idle-in-transaction limit."""
        ...


def database_limits() -> DatabaseLimits:
    """Return the limits in force."""
    return _LIMITS[0]


def set_database_limits(settings: DatabaseSettings) -> None:
    """Change the limits live (settings refresh of web and worker, and start-up)."""
    _LIMITS[0] = DatabaseLimits(
        lock_timeout_ms=settings.database_lock_timeout_ms,
        statement_timeout_s=settings.database_statement_timeout_s,
        idle_in_transaction_timeout_s=settings.database_idle_in_transaction_timeout_s,
    )


def set_slow_query_ms(milliseconds: int) -> None:
    """Change the ``sql.slow`` threshold live (settings refresh of web and worker)."""
    _SLOW_QUERY_MS[0] = milliseconds


def _before_execute(
    _conn: Connection, _cursor: Any, _statement: str, _params: Any, context: Any, _many: bool
) -> None:
    """Note when the statement starts."""
    if context is not None:
        setattr(context, _STARTED, perf_counter())


def _after_execute(
    _conn: Connection, _cursor: Any, _statement: str, _params: Any, context: Any, _many: bool
) -> None:
    """Trace the statement's kind and table when it took longer than the threshold."""
    started = getattr(context, _STARTED, None) if context is not None else None
    if started is None:
        return
    ms = int((perf_counter() - started) * 1000)
    if ms < _SLOW_QUERY_MS[0]:
        return
    compiled = getattr(context, "compiled", None)
    statement = getattr(compiled, "statement", None)
    tracer.trace(
        "sql.slow",
        statement=type(statement).__name__ if statement is not None else "raw",
        table=_first_table(statement),
        ms=ms,
    )


def _first_table(statement: Any) -> str:
    """The name of the first table a compiled statement touches, or an empty string."""
    table = getattr(statement, "table", None)
    if table is None:
        froms = getattr(statement, "get_final_froms", None)
        tables = froms() if callable(froms) else []
        table = tables[0] if tables else None
    name = getattr(table, "name", None)
    return str(name) if name is not None else ""


def _sqlite_connect(busy_timeout_ms: int | None, dbapi_connection: Any, _record: Any) -> None:
    """Disable implicit transactions and apply auto-vacuum, WAL, foreign keys, lock timeout.

    ``busy_timeout_ms`` of ``None`` is the lock timeout in force when the connection opens, so a
    change of ``DATABASE_LOCK_TIMEOUT_MS`` reaches every connection opened after it.
    """
    if busy_timeout_ms is None:
        busy_timeout_ms = database_limits().lock_timeout_ms
    dbapi_connection.isolation_level = None
    cursor = dbapi_connection.cursor()
    # Takes effect only before the first table exists; existing files are converted once.
    cursor.execute("PRAGMA auto_vacuum=INCREMENTAL")
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    # Fixed privacy rule (WP-A3): deleted and purged content is overwritten with zeros, not left
    # in freed page space. Not a setting: switching it off would defeat the retention rules.
    cursor.execute("PRAGMA secure_delete=ON")
    cursor.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
    cursor.close()


def _sqlite_begin(conn: Connection) -> None:
    """Emit ``BEGIN`` or ``BEGIN IMMEDIATE`` according to the connection's options."""
    mode: BeginMode = conn.get_execution_options().get(BEGIN_MODE_OPTION, "DEFERRED")
    if mode not in ("DEFERRED", "IMMEDIATE"):
        raise ValueError(f"unsupported {BEGIN_MODE_OPTION}: {mode!r}")
    started = perf_counter()
    conn.exec_driver_sql(f"BEGIN {mode}")
    if mode == "IMMEDIATE":
        conn.info[LOCK_WAIT_INFO] = perf_counter() - started


def _tls_context(root_cert: Path | None) -> ssl.SSLContext:
    """Return the TLS context for a PostgreSQL host: certificate and host name checked.

    The system's authorities are used unless ``root_cert`` names the CA of the database host.
    TLS 1.2 is the lowest version. Never switched off (ADR 0141 point 10).
    """
    context = ssl.create_default_context(cafile=str(root_cert) if root_cert else None)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


def _postgresql_arguments(url: str, root_cert: Path | None) -> dict[str, Any]:
    """Return the driver arguments of a PostgreSQL engine: keepalives and TLS.

    The timeouts are set per transaction (``write_lock.apply_limits``), so they are live.
    """
    server_settings = {"application_name": "openplanner", **KEEPALIVE_SETTINGS}
    arguments: dict[str, Any] = {
        "server_settings": server_settings,
        "timeout": CONNECT_TIMEOUT_SECONDS,
    }
    if not is_local(url):
        arguments["ssl"] = _tls_context(root_cert)
    return arguments


def create_engine(
    database_url: str,
    busy_timeout_ms: int | None = None,
    pool_size: int = POOL_SIZE,
    ssl_root_cert: Path | None = None,
) -> AsyncEngine:
    """Create the async engine for ``database_url``.

    For a file-based SQLite URL the parent directory is created; every connection gets the
    pragmas and explicit transaction control described in the module docstring. A PostgreSQL URL
    gets a pool of at most ``pool_size`` connections, ``READ COMMITTED`` and the arguments of
    ``_postgresql_arguments``.

    Args:
        database_url: SQLAlchemy URL, e.g. ``sqlite+aiosqlite:///data/booking.db``.
        busy_timeout_ms: How long a SQLite writer waits for the lock (tests use a short value);
            the ``DATABASE_LOCK_TIMEOUT_MS`` in force when ``None``.
        pool_size: PostgreSQL connections kept open.
        ssl_root_cert: CA file for a PostgreSQL host other than this machine.

    Returns:
        A pooled ``AsyncEngine``. The caller owns it and must ``dispose()`` it.
    """
    url = make_url(database_url)
    if url.get_backend_name() == SQLITE and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)

    # Fixed privacy rule (ASVS V16.2.5): a failing statement must not carry its bound values
    # (names, addresses) into the exception text and from there into a traceback log.
    if dialect(database_url) == POSTGRESQL:
        engine = create_async_engine(
            url,
            pool_pre_ping=True,
            hide_parameters=True,
            pool_size=pool_size,
            max_overflow=0,
            isolation_level="READ COMMITTED",
            connect_args=_postgresql_arguments(database_url, ssl_root_cert),
        )
    else:
        engine = create_async_engine(url, pool_pre_ping=True, hide_parameters=True)
    event.listen(engine.sync_engine, "before_cursor_execute", _before_execute)
    event.listen(engine.sync_engine, "after_cursor_execute", _after_execute)
    if engine.dialect.name == SQLITE:
        event.listen(engine.sync_engine, "connect", partial(_sqlite_connect, busy_timeout_ms))
        event.listen(engine.sync_engine, "begin", _sqlite_begin)
    return engine


def engine_for(settings: DatabaseSettings) -> AsyncEngine:
    """Create the engine the settings describe, and put their limits in force.

    The one way the web process, the worker and the CLI open the database.
    """
    set_database_limits(settings)
    return create_engine(
        settings.database_url,
        pool_size=settings.database_pool_size,
        ssl_root_cert=settings.database_ssl_root_cert,
    )


async def ping(engine: AsyncEngine) -> None:
    """Run ``SELECT 1``.

    Raises:
        Exception: Whatever the driver raises when the database is unreachable.
    """
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def is_reachable(engine: AsyncEngine) -> bool:
    """Return whether the database answers, logging a failure without its details.

    Only the exception type is logged: driver messages can contain file paths or
    connection strings with credentials.
    """
    try:
        await ping(engine)
    except Exception as exc:
        log.warning("database.unreachable", error=type(exc).__name__)
        return False
    return True
