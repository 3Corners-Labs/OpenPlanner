"""A start that fails still closes the outbound clients and the engine the app had built."""

import asyncio

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

import app.main as main_module
from app.config import Settings
from app.main import create_app


async def test_a_failing_start_closes_both_outbound_clients_and_the_engine(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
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
    app = create_app(settings)

    with pytest.raises(RuntimeError, match="start-up refused"):
        async with app.router.lifespan_context(app):
            pytest.fail("the lifespan must not start")

    # The settings reloader and the log shipper had started; a task left running would keep a
    # database connection in use after the engine was disposed.
    assert asyncio.all_tasks() == {asyncio.current_task()}
    for client in (app.state.http, app.state.provider_http):
        assert isinstance(client, httpx.AsyncClient)
        assert client.is_closed
    assert disposed == [app.state.engine]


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
