"""An aiosqlite connection that is never closed names the test and the line that opened it."""

import gc
import warnings
from pathlib import Path

import aiosqlite
import pytest

THIS_FILE = "tests/test_connection_origins.py"


async def _open_and_drop(path: Path) -> None:
    connection = await aiosqlite.connect(path)
    del connection
    gc.collect()  # in case a cycle keeps it


async def test_an_unclosed_connection_names_the_test_and_the_line_that_opened_it(
    tmp_path: Path, request: pytest.FixtureRequest
) -> None:
    with pytest.warns(ResourceWarning) as caught:
        await _open_and_drop(tmp_path / "leak.db")

    message = str(caught[0].message)
    assert f"opened in {request.node.nodeid}" in message
    assert f"{THIS_FILE}:" in message
    assert "in _open_and_drop" in message


async def test_the_worker_thread_stops_even_when_the_warning_is_an_error(tmp_path: Path) -> None:
    connection = await aiosqlite.connect(tmp_path / "leak.db")
    worker = connection._thread
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        with pytest.raises(ResourceWarning, match="was deleted before being closed"):
            connection.__del__()
    worker.join(timeout=5)
    assert not worker.is_alive()


async def test_a_closed_connection_warns_about_nothing(tmp_path: Path) -> None:
    async with aiosqlite.connect(tmp_path / "closed.db") as connection:
        await connection.execute("select 1")
    del connection
    with warnings.catch_warnings():
        warnings.simplefilter("error", ResourceWarning)
        gc.collect()
