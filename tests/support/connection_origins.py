"""Name the test that opened an aiosqlite connection nobody closed.

aiosqlite warns when a connection is collected while still open. The suite turns that warning
into an error, and pytest reports it in whichever test runs when the garbage collector gets to
the connection, which is rarely the test that opened it. This module records, for every
connection, the test that was running and the frames of ``app/`` and ``tests/`` that opened it,
and puts both in the warning, so the report points at the cause.
"""

import os
import traceback
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiosqlite.core import Connection

ROOT = str(Path(__file__).resolve().parents[2]) + "/"
OWN = (ROOT + "app/", ROOT + "tests/")
"""Frames worth showing: the code of this repository, not pytest's, asyncio's or SQLAlchemy's."""
FRAMES = 40
"""How far back the stack is read when a connection is opened."""


def opened_where() -> str:
    """Return the running test and phase, and the frames of this repository that led here.

    pytest names the test and its phase (setup, call, teardown) in ``PYTEST_CURRENT_TEST``.
    """
    running = os.environ.get("PYTEST_CURRENT_TEST", "<outside a test>")
    frames = [
        f"  {frame.filename.removeprefix(ROOT)}:{frame.lineno} in {frame.name}"
        for frame in traceback.extract_stack(limit=FRAMES)
        if frame.filename.startswith(OWN) and frame.filename != __file__
    ]
    return "\n".join([f"opened in {running}", *frames])


def unclosed_message(connection: Connection) -> str:
    """Return the text of the warning for ``connection``, with where it was opened."""
    origin = getattr(connection, "_opened_where", "opened before the tracker was installed")
    return f"{connection!r} was deleted before being closed; {origin}"


def install() -> Callable[[], None]:
    """Record the origin of every connection; return the function that undoes it."""
    original_init = Connection.__init__
    original_del = Connection.__del__

    def init(self: Connection, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        self._opened_where = opened_where()  # type: ignore[attr-defined]

    def collected(self: Connection) -> None:
        if self._connection is None:
            return
        try:
            warnings.warn(unclosed_message(self), ResourceWarning, stacklevel=1)
        finally:
            self.stop()  # as aiosqlite does: end the worker thread, even when the warning raised

    Connection.__init__ = init  # type: ignore[method-assign]
    Connection.__del__ = collected  # type: ignore[method-assign]

    def uninstall() -> None:
        Connection.__init__ = original_init  # type: ignore[method-assign]
        Connection.__del__ = original_del  # type: ignore[method-assign]

    return uninstall
