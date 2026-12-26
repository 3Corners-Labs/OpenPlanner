"""Record the engines and HTTP clients a test's code closes, for the start-failure tests."""

from dataclasses import dataclass, field

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine


@dataclass
class Closes:
    """What was closed while the recording ran."""

    engines: list[AsyncEngine] = field(default_factory=list)
    clients: list[httpx.AsyncClient] = field(default_factory=list)


def record_closes(monkeypatch: pytest.MonkeyPatch) -> Closes:
    """Record every ``AsyncEngine.dispose`` and ``httpx.AsyncClient.aclose`` from now on."""
    closes = Closes()
    real_dispose = AsyncEngine.dispose
    real_aclose = httpx.AsyncClient.aclose

    async def dispose(self: AsyncEngine, close: bool = True) -> None:
        closes.engines.append(self)
        await real_dispose(self, close)

    async def aclose(self: httpx.AsyncClient) -> None:
        closes.clients.append(self)
        await real_aclose(self)

    monkeypatch.setattr(AsyncEngine, "dispose", dispose)
    monkeypatch.setattr(httpx.AsyncClient, "aclose", aclose)
    return closes
