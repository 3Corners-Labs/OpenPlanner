"""A recipient of the alerts stops a heavy change by the link in its message (ADR 0162)."""

from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest

from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.integrations import secret_box
from app.config import Settings
from app.domain.held_changes import (
    ApprovalMode,
    HeldChange,
    HeldKind,
    HeldRequest,
    HeldState,
    Line,
)
from app.domain.tokens import hash_token
from tests.fakes.clock import FixedClock
from tests.support.app_client import app_client
from tests.support.domain import NOW
from tests.support.participant import SAME_ORIGIN

TOKEN = "b2" * 32
PAGE = f"/alerts/stop/{TOKEN}"


@pytest.fixture
async def site(demo_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        yield client


def _uow(site: httpx.AsyncClient) -> SqlUnitOfWork:
    app = site._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    return SqlUnitOfWork(app.state.engine, secret_box(app.state.settings))


@pytest.fixture(autouse=True)
async def waiting(site: httpx.AsyncClient) -> None:
    async with _uow(site).locked() as tx:
        await tx.add_held_change(
            HeldChange(
                None,
                HeldKind.LOG_DESTINATION_DELETE,
                "demo",
                ApprovalMode.ONE_ADMINISTRATOR,
                timedelta(hours=24),
                "sub-super",
                NOW,
                "salt",
                hash_token(TOKEN),
                request=HeldRequest("/admin/logging/1/delete", "", (Line("l", "vertrouwelijk"),)),
            )
        )


async def _state(site: httpx.AsyncClient) -> HeldState:
    async with _uow(site).read() as tx:
        (change,) = await tx.held_changes()
    return change.state


async def test_opening_the_link_stops_nothing_and_the_button_does(site: httpx.AsyncClient) -> None:
    page = await site.get(PAGE, params={"lang": "en"})
    assert page.status_code == 200
    assert "Remove a log destination" in page.text
    assert "sub-super" not in page.text
    assert "vertrouwelijk" not in page.text  # who may see what changes logs in
    assert page.headers["cache-control"] == "no-store"
    assert await _state(site) is HeldState.WAITING

    stopped = await site.post(PAGE, headers=SAME_ORIGIN)

    assert (stopped.status_code, stopped.headers["location"]) == (303, "/alerts/stopped")
    assert "is gestopt" in (await site.get("/alerts/stopped", params={"lang": "nl"})).text
    assert await _state(site) is HeldState.STOPPED


async def test_a_used_and_a_made_up_link_get_the_same_answer(site: httpx.AsyncClient) -> None:
    await site.post(PAGE, headers=SAME_ORIGIN)

    used = await site.post(PAGE, headers=SAME_ORIGIN)
    unknown = await site.get(f"/alerts/stop/{'0' * 64}")

    assert (used.status_code, unknown.status_code) == (404, 404)
    assert "Er is niets te stoppen" in used.text
    assert "Er is niets te stoppen" in unknown.text


async def test_another_website_cannot_stop_it(site: httpx.AsyncClient) -> None:
    refused = await site.post(PAGE, headers={"sec-fetch-site": "cross-site"})

    assert refused.status_code == 403
    assert await _state(site) is HeldState.WAITING


async def test_guessing_links_runs_into_the_limit(demo_settings: Settings) -> None:
    limited = demo_settings.model_copy(update={"rate_limit_enabled": True})
    async with app_client(limited, FixedClock(NOW)) as guessed:
        answers = [(await guessed.get(f"/alerts/stop/{n:064x}")).status_code for n in range(80)]

    assert (answers[0], answers[-1]) == (404, 429)
