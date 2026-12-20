"""A start that fails still closes the outbound clients the app built before it began."""

import httpx
import pytest

import app.main as main_module
from app.config import Settings
from app.main import create_app


async def test_a_failing_start_closes_both_outbound_clients(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("start-up refused")

    monkeypatch.setattr(main_module, "update_service", refuse)
    app = create_app(settings)

    with pytest.raises(RuntimeError, match="start-up refused"):
        async with app.router.lifespan_context(app):
            pytest.fail("the lifespan must not start")

    for client in (app.state.http, app.state.provider_http):
        assert isinstance(client, httpx.AsyncClient)
        assert client.is_closed
