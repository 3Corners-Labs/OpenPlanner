"""No code in ``app/`` opens a transaction that could write without taking the write lock.

On SQLite a stray writer is still serialised by the file lock; on PostgreSQL nothing would
serialise it (ADR 0143 point 5). So every way to open a session or a connection is listed here
with the reason it only reads, and a new one fails this test until it is listed or goes through
``locked_session``.
"""

import ast
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[3] / "app"

READS_ONLY = {
    "adapters/db/credentials.py": "get and get_many read; update and delete use locked_session",
    "adapters/db/identity_providers.py": "credentials() reads the provider to log in",
    "adapters/db/log_destinations.py": "enabled() and one() read the destinations",
    "adapters/db/reports.py": "get and guest_check_passed read; put uses locked_session",
    "adapters/db/uow.py": "read() is the read-only transaction; locked_session is the writer",
    "adapters/db/updates.py": "last_running_version reads before the migration runs",
    "adapters/db/rotation.py": "counters of sealed values: reads only",
    "adapters/db/maintenance.py": "SQLite pragmas (PostgreSQL branches come with ADR 0143 step 3)",
    "adapters/db/engine.py": "the reachability probe reads one row",
    "adapters/db/upgrade_fixture.py": "test tooling for a SQLite file: bulk insert and inspection",
}
"""Module (below ``app/``) to why its sessions and connections need no write lock."""

OPENERS = {"AsyncSession", "connect", "begin"}


def _openers(path: Path) -> list[int]:
    """Return the lines where ``path`` opens a session or a connection."""
    lines: list[int] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        name = function.id if isinstance(function, ast.Name) else None
        if isinstance(function, ast.Attribute):
            name = function.attr
        if name in OPENERS and _is_database_call(node):
            lines.append(node.lineno)
    return lines


def _is_database_call(node: ast.Call) -> bool:
    """Return whether ``node`` is ``AsyncSession(...)``, ``engine.connect()`` or ``.begin()``.

    ``begin()`` and ``connect()`` also exist on other objects (``session.begin()`` is the
    transaction of a session that is opened elsewhere); only engine-like receivers count.
    """
    function = node.func
    if isinstance(function, ast.Name):
        return function.id == "AsyncSession"
    assert isinstance(function, ast.Attribute)
    receiver = ast.unparse(function.value)
    return function.attr in {"connect", "begin"} and "engine" in receiver


def _modules() -> list[Path]:
    """Return every module below ``app/adapters`` and ``app/jobs`` that opens one."""
    return sorted(
        path
        for folder in ("adapters", "jobs", "admin", "api", "web")
        for path in (APP / folder).rglob("*.py")
        if _openers(path)
    )


@pytest.mark.parametrize("path", _modules(), ids=lambda p: str(p.relative_to(APP)))
def test_a_module_that_opens_a_session_is_listed_with_its_reason(path: Path) -> None:
    assert str(path.relative_to(APP)) in READS_ONLY, (
        f"{path.relative_to(APP)} opens a session or connection: use locked_session for a "
        "write, or list it in READS_ONLY with the reason it only reads"
    )


def test_every_listed_module_still_opens_one() -> None:
    """The list does not outlive the code it excuses."""
    found = {str(path.relative_to(APP)) for path in _modules()}
    assert set(READS_ONLY) <= found
