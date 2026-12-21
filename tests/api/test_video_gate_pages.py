"""A service with video takes no booking while its chain is down (ADR 0139 points 7 and 8).

The demo group gets a Webex host. The test app has no Webex Service App, so its chain cannot
make a meeting and the gate closes: the public page, the form, the booking route and the widget
answer for it. A working chain (a provider, a fresh check, a live worker) leaves the page as it
was, and the organisation's policy ``book_and_warn`` takes the booking and leaves a trace.
"""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import AuditEventRow, BookingRow
from app.adapters.db.uow import SqlUnitOfWork
from app.config import Settings
from app.domain.call_service import CallService
from app.domain.checks import CheckArea, CheckStatus, Finding, GroupCheck
from app.domain.video_gate import WARNED_EVENT
from app.domain.worker_check import WorkerHeartbeat
from tests.fakes.clock import FixedClock
from tests.support.app_client import app_client
from tests.support.domain import NOW
from tests.support.participant import FRIDAY_0900, SAME_ORIGIN, book
from tests.support.widget import ADA, BASE, SITE, embed

pytestmark = pytest.mark.video_gate

CALENDAR = "data-calendar"
REFUSED_TEXT = "Boeken is tijdelijk niet mogelijk"
OK = Finding(CheckArea.WEBEX, "webex.host.ok", CheckStatus.OK)


@pytest.fixture
async def video(demo_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """The app with demo's group on a Webex host and embedded on ``SITE``."""
    await embed(demo_settings)
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        await _store(client)
        yield client


def _app(client: httpx.AsyncClient) -> Any:
    return client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001


async def _store(
    client: httpx.AsyncClient, *, age: timedelta | None = None, policy: str | None = None
) -> None:
    """Give the demo group a host; with ``age`` also a fresh check and a live worker."""
    app = _app(client)
    async with SqlUnitOfWork(app.state.engine).locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_group(replace(group, video_host_email="host@example.org"))
        if age is not None:
            await tx.save_group_check(GroupCheck(group.id, NOW - age, (OK,)))
            version = app.state.settings.app_version
            await tx.save_worker_heartbeat(WorkerHeartbeat(NOW, version, ("create_video_room",)))
        if policy is not None:
            demo = await tx.get_organisation("demo")
            assert demo is not None
            await tx.save_organisation_setting(demo.id, "video_unavailable_policy", policy, NOW)
            await tx.bump_settings_version()
    await app.state.live_settings.refresh()


def _with_a_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    async def provider(self: CallService, group: object) -> bool:
        return True

    monkeypatch.setattr(CallService, "can_make_meetings", provider)


async def _rows(client: httpx.AsyncClient, table: Any, *where: Any) -> int:
    async with AsyncSession(_app(client).state.engine) as session:
        return int(await session.scalar(select(func.count()).select_from(table).where(*where)) or 0)


async def test_the_page_offers_no_times_and_says_why(video: httpx.AsyncClient) -> None:
    page = await video.get("/g/demo")

    assert page.status_code == 200
    assert REFUSED_TEXT in page.text
    assert CALENDAR not in page.text
    assert "webex" not in page.text.lower()  # what is broken stays in the system log


async def test_the_page_says_it_in_the_participants_language(video: httpx.AsyncClient) -> None:
    page = await video.get("/g/demo?lang=en")

    assert "Booking is temporarily unavailable" in page.text


async def test_the_form_sends_the_visitor_back_to_the_page(video: httpx.AsyncClient) -> None:
    response = await video.get(f"/g/demo/book?start={FRIDAY_0900}")

    assert (response.status_code, response.headers["location"]) == (303, "/g/demo")


async def test_the_booking_route_refuses_and_places_nothing(video: httpx.AsyncClient) -> None:
    response = await book(video)

    assert response.status_code == 409
    assert "videoverbinding" in response.text
    assert "webex.host" not in response.text
    assert await _rows(video, BookingRow) == 0


async def test_the_widget_answers_409_with_a_stable_code(video: httpx.AsyncClient) -> None:
    availability = await video.get(f"{BASE}/availability", headers={"origin": SITE})
    booking = await video.post(f"{BASE}/bookings", json=ADA, headers={"origin": SITE})

    for refused in (availability, booking):
        assert refused.status_code == 409
        assert refused.json()["error"] == "video_unavailable"
    assert await _rows(video, BookingRow) == 0


async def test_a_working_chain_leaves_the_page_open(
    video: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_a_provider(monkeypatch)
    await _store(video, age=timedelta(hours=1))

    page = await video.get("/g/demo")
    booked = await book(video)

    assert (REFUSED_TEXT in page.text, CALENDAR in page.text) == (False, True)
    assert booked.status_code == 303


async def test_a_check_older_than_the_limit_closes_the_page_again(
    video: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_a_provider(monkeypatch)
    await _store(video, age=timedelta(hours=49))  # the limit is 48 hours

    page = await video.get("/g/demo")

    assert REFUSED_TEXT in page.text


async def test_book_and_warn_takes_the_booking_and_leaves_a_trace(
    video: httpx.AsyncClient,
) -> None:
    await _store(video, policy="book_and_warn")

    page = await video.get("/g/demo")
    booked = await book(video)

    assert REFUSED_TEXT not in page.text
    assert booked.status_code == 303
    assert await _rows(video, BookingRow) == 1
    assert await _rows(video, AuditEventRow, AuditEventRow.action == WARNED_EVENT) == 1


async def test_a_group_without_a_host_is_never_affected(demo_settings: Settings) -> None:
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        page = await client.get("/g/demo")
        booked = await client.post(
            "/g/demo/book",
            data={
                "start": FRIDAY_0900,
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "ada@example.org",
                "phone": "",
            },
            headers=SAME_ORIGIN,
        )

    assert REFUSED_TEXT not in page.text
    assert booked.status_code == 303


def test_the_availability_route_documents_its_409(video: httpx.AsyncClient) -> None:
    """The OpenAPI of the widget lists the refusal the availability route can answer."""
    spec = _app(video).openapi()

    assert "409" in spec["paths"]["/api/v1/widget/{org}/{group}/availability"]["get"]["responses"]
