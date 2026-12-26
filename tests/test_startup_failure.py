"""A start that fails still closes the outbound clients and the engine the app had built."""

import asyncio

import httpx
import pytest
import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

import app.main as main_module
from app.adapters.log_shipping import LogShipper
from app.config import Settings
from app.main import create_app


async def _broken(*_args: object, **_kwargs: object) -> None:
    raise ValueError("background task broke")


@pytest.mark.parametrize("tasks_broke", [False, True], ids=["tasks running", "tasks broke"])
async def test_a_failing_start_closes_both_outbound_clients_and_the_engine(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, tasks_broke: bool
) -> None:
    disposed: list[AsyncEngine] = []
    real_dispose = AsyncEngine.dispose

    async def dispose(self: AsyncEngine, close: bool = True) -> None:
        disposed.append(self)
        await real_dispose(self, close)

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("start-up refused")

    monkeypatch.setattr(AsyncEngine, "dispose", dispose)
    monkeypatch.setattr(main_module, "update_service", refuse)
    # The app's own logging setup would replace the capture below.
    monkeypatch.setattr(main_module, "configure_logging", lambda *_a, **_k: None)
    if tasks_broke:  # a task that died earlier must not hide why the start failed
        monkeypatch.setattr(main_module, "keep_current", _broken)
        monkeypatch.setattr(LogShipper, "run", _broken)
    app = create_app(settings)

    with (
        structlog.testing.capture_logs() as logs,
        pytest.raises(RuntimeError, match="start-up refused"),
    ):
        async with app.router.lifespan_context(app):
            pytest.fail("the lifespan must not start")

    # The settings reloader and the log shipper had started; a task left running would keep a
    # database connection in use after the engine was disposed.
    assert asyncio.all_tasks() == {asyncio.current_task()}
    for client in (app.state.http, app.state.provider_http):
        assert isinstance(client, httpx.AsyncClient)
        assert client.is_closed
    assert disposed == [app.state.engine]
    failed = {(e["task"], e["error"]) for e in logs if e["event"] == "web.task_failed"}
    expected = {("settings_reload", "ValueError"), ("log_shipping", "ValueError")}
    assert failed == (expected if tasks_broke else set())


async def test_a_close_that_fails_does_not_keep_the_others_from_closing(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[httpx.AsyncClient] = []
    real_aclose = httpx.AsyncClient.aclose

    async def aclose(self: httpx.AsyncClient) -> None:
        attempts.append(self)
        if len(attempts) == 1:
            raise RuntimeError("close refused")
        await real_aclose(self)

    monkeypatch.setattr(httpx.AsyncClient, "aclose", aclose)
    app = create_app(settings)

    with pytest.raises(RuntimeError, match="close refused"):
        async with app.router.lifespan_context(app):
            pass

    assert len(attempts) == 2  # the second client was closed although the first close raised


async def test_a_stop_that_is_cancelled_itself_ends_the_task_and_passes_the_cancel_on() -> None:
    cleaned_up = asyncio.Event()

    async def holds_a_connection() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            await asyncio.sleep(0.01)  # returning the connection takes a moment
            cleaned_up.set()

    task = asyncio.create_task(holds_a_connection())
    await asyncio.sleep(0)
    waiting = asyncio.create_task(main_module._cancelled(task, "slow"))
    await asyncio.sleep(0.001)  # the task is in its cleanup now
    waiting.cancel()  # a second cancel must not cut that cleanup off

    with pytest.raises(asyncio.CancelledError):
        await waiting
    # Before the stop returns: the task is over and its cleanup ran, so the engine can go.
    assert task.cancelled()
    assert cleaned_up.is_set()
