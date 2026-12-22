"""The seeded states of ADR 0139 step 5, read through the public pages of a real app.

The end-to-end spec (``e2e/tests/chain-gate.spec.ts``) asserts the same three pages on the CI
stack; this test proves the seed makes them without a browser, so ``make check`` catches a seed
that no longer produces the state.
"""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.adapters.chain_gate_seed import FAILED_SLUG, NO_HOST_SLUG, WORKING_SLUG, seed_chain_gate
from app.config import Settings
from tests.fakes.clock import FixedClock
from tests.support.app_client import app_client
from tests.support.domain import NOW

REFUSED_TEXT = "Boeken is tijdelijk niet mogelijk"
pytestmark = pytest.mark.video_gate

CALENDAR = "data-calendar"


@pytest.fixture
async def seeded(demo_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        app: Any = client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
        paths = await seed_chain_gate(app.state.engine, demo_settings, NOW)
        assert paths == [f"/g/{NO_HOST_SLUG}", f"/g/{FAILED_SLUG}", f"/g/{WORKING_SLUG}"]
        await app.state.live_settings.refresh()
        yield client


async def test_a_group_without_a_host_takes_bookings_as_before(seeded: httpx.AsyncClient) -> None:
    page = await seeded.get(f"/g/{NO_HOST_SLUG}")

    assert page.status_code == 200
    assert REFUSED_TEXT not in page.text
    assert CALENDAR in page.text


async def test_a_failed_check_closes_the_group(seeded: httpx.AsyncClient) -> None:
    page = await seeded.get(f"/g/{FAILED_SLUG}")

    assert page.status_code == 200
    assert REFUSED_TEXT in page.text
    assert CALENDAR not in page.text


async def test_a_working_chain_is_bookable(seeded: httpx.AsyncClient) -> None:
    page = await seeded.get(f"/g/{WORKING_SLUG}")

    assert page.status_code == 200
    assert REFUSED_TEXT not in page.text
    assert CALENDAR in page.text
