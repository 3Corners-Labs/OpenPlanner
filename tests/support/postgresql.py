"""A PostgreSQL database per test, for the tests that run against the external database.

``TEST_POSTGRESQL_URL`` names a server (a URL of a role that may create databases, on its
``postgres`` database). The tests skip without it; CI starts a service container and sets it
(ADR 0141 point 14). The schema is made once per process from the models and copied per test
(``CREATE DATABASE ... TEMPLATE``), so each test has an empty database of its own in milliseconds.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Coroutine
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from itertools import count
from typing import Any

from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.adapters.db.models import Base

ENVIRONMENT_VARIABLE = "TEST_POSTGRESQL_URL"
"""Where the tests find the server."""

_NUMBERS = count(1)
_TEMPLATE = f"op_template_{os.getpid()}"


def server_url() -> str | None:
    """Return the URL of the test server, or ``None`` when the tests have none."""
    return os.environ.get(ENVIRONMENT_VARIABLE)


def _admin(url: str) -> AsyncEngine:
    """Return an engine for creating and dropping databases (no transaction around them)."""
    return create_async_engine(url, isolation_level="AUTOCOMMIT")


async def _create_template(url: str) -> None:
    """Create this process's template database, with every table of the models."""
    admin = _admin(url)
    async with admin.connect() as connection:
        await connection.execute(text(f'DROP DATABASE IF EXISTS "{_TEMPLATE}" WITH (FORCE)'))
        await connection.execute(text(f'CREATE DATABASE "{_TEMPLATE}"'))
    await admin.dispose()
    template = create_async_engine(make_url(url).set(database=_TEMPLATE))
    async with template.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    await template.dispose()


def _run(coroutine: Coroutine[Any, Any, None]) -> None:
    """Run ``coroutine`` to the end on a loop of its own, in its own thread.

    A session fixture may be set up while a test's event loop is running, and ``asyncio.run``
    refuses to start inside one.
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(asyncio.run, coroutine).result()


def make_template(url: str) -> None:
    """Create the template database (once per process)."""
    _run(_create_template(url))


def drop_template(url: str) -> None:
    """Drop the template database again."""

    async def drop() -> None:
        admin = _admin(url)
        async with admin.connect() as connection:
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{_TEMPLATE}" WITH (FORCE)'))
        await admin.dispose()

    _run(drop())


@asynccontextmanager
async def fresh_database(url: str) -> AsyncIterator[str]:
    """Yield the URL of a new database, a copy of the template, and drop it afterwards."""
    name = f"op_test_{os.getpid()}_{next(_NUMBERS)}"
    admin = _admin(url)
    async with admin.connect() as connection:
        await connection.execute(text(f'CREATE DATABASE "{name}" TEMPLATE "{_TEMPLATE}"'))
    try:
        yield make_url(url).set(database=name).render_as_string(hide_password=False)
    finally:
        async with admin.connect() as connection:
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        await admin.dispose()
