"""A recipient of the alerts confirms by the link in a test alert (ADR 0162 step 2)."""

from collections.abc import AsyncIterator
from datetime import timedelta

import httpx
import pytest

from app.adapters.db.uow import SqlUnitOfWork
from app.config import Settings
from app.domain.alert_model import AlertChannelKind, AlertTarget
from app.domain.tokens import hash_token
from tests.fakes.clock import FixedClock
from tests.support.app_client import app_client
from tests.support.domain import NOW
from tests.support.participant import SAME_ORIGIN

TOKEN = "a1" * 32
PAGE = f"/alerts/confirm/{TOKEN}"


@pytest.fixture
def clock() -> FixedClock:
    return FixedClock(NOW)


@pytest.fixture
async def site(demo_settings: Settings, clock: FixedClock) -> AsyncIterator[httpx.AsyncClient]:
    async with app_client(demo_settings, clock) as client:
        yield client


def _uow(site: httpx.AsyncClient) -> SqlUnitOfWork:
    app = site._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    return SqlUnitOfWork(app.state.engine)


@pytest.fixture(autouse=True, params=["platform", "demo"])
async def asked(site: httpx.AsyncClient, request: pytest.FixtureRequest) -> None:
    """A target of the platform or of one of the two organisations, with an open question."""
    async with _uow(site).locked() as tx:
        owner = await tx.get_organisation(request.param)
        await tx.add_alert_target(
            AlertTarget(
                None,
                owner.id if owner else None,
                AlertChannelKind.EMAIL,
                "ops@voorbeeld.nl",
                asked_at=NOW,
                question_hash=hash_token(TOKEN),
            )
        )


async def _confirmed(site: httpx.AsyncClient) -> bool:
    async with _uow(site).read() as tx:
        (target,) = await tx.all_alert_targets()
    return target.confirmed_at is not None


async def test_opening_the_link_confirms_nothing_and_the_button_does(
    site: httpx.AsyncClient,
) -> None:
    page = await site.get(PAGE, params={"lang": "en"})
    assert page.status_code == 200
    assert "Do you get the alerts" in page.text
    assert page.headers["cache-control"] == "no-store"
    assert "ops@" not in page.text  # a forwarded link shows no address
    assert not await _confirmed(site)

    done = await site.post(PAGE, headers=SAME_ORIGIN)
    assert (done.status_code, done.headers["location"]) == (303, "/alerts/confirmed")
    assert await _confirmed(site)
    assert "this address is confirmed" in (await site.get("/alerts/confirmed")).text


async def test_a_used_link_and_a_made_up_link_get_the_same_answer(site: httpx.AsyncClient) -> None:
    await site.post(PAGE, headers=SAME_ORIGIN)
    used = await site.get(PAGE)
    guessed = await site.get("/alerts/confirm/" + "b2" * 32)
    posted = await site.post("/alerts/confirm/" + "b2" * 32, headers=SAME_ORIGIN)
    assert used.status_code == guessed.status_code == posted.status_code == 404
    assert "Deze link werkt niet meer" in used.text
    assert used.text == guessed.text == posted.text


async def test_a_link_stops_working_after_its_time(
    site: httpx.AsyncClient, clock: FixedClock
) -> None:
    clock.advance(timedelta(days=18))
    assert (await site.post(PAGE, headers=SAME_ORIGIN)).status_code == 404
    assert not await _confirmed(site)


async def test_another_site_cannot_press_the_button(site: httpx.AsyncClient) -> None:
    refused = await site.post(PAGE, headers={"sec-fetch-site": "cross-site"})
    assert refused.status_code == 403
    assert not await _confirmed(site)


async def test_guessing_links_runs_into_the_limit(
    demo_settings: Settings, clock: FixedClock
) -> None:
    limited = demo_settings.model_copy(update={"rate_limit_enabled": True})
    async with app_client(limited, clock) as site:
        answers = [
            (await site.get(f"/alerts/confirm/{number:064x}")).status_code for number in range(80)
        ]
    assert answers[0] == 404
    assert answers[-1] == 429
