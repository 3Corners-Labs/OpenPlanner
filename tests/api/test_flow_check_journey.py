"""The synthetic booking of ADR 0139 against the real app, with a fake test mailbox.

The demo group is booked as the test participant: slot, booking, mail, confirm, meeting, cancel.
The test app has no worker, so the meeting is written into the booking while the run waits for it.
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import BookingRow
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.flow_check import FlowChecker, MailpitMailbox
from app.config import Settings
from app.domain.flow_check import FlowReport, FlowStep
from tests.fakes.clock import FixedClock
from tests.support.app_client import app_client
from tests.support.domain import NOW
from tests.support.participant import emailed_token

ADDRESS = "flowcheck@example.org"


class _Mailbox:
    """The test mailbox: the token of the newest booking, as its mail would carry it."""

    def __init__(self, client: httpx.AsyncClient, *, delivers: bool = True) -> None:
        self._client = client
        self._delivers = delivers
        self.cleared: list[str] = []

    async def management_token(self, address: str) -> str | None:
        return await emailed_token(self._client) if self._delivers else None

    async def clear(self, address: str) -> None:
        self.cleared.append(address)


@pytest.fixture
async def site(demo_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        yield client


def _app(client: httpx.AsyncClient) -> Any:
    return client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001


async def _run(
    site: httpx.AsyncClient,
    mailbox: _Mailbox,
    sleep: Callable[[float], Awaitable[None]],
) -> FlowReport:
    async with httpx.AsyncClient(
        transport=site._transport,  # type: ignore[attr-defined]  # noqa: SLF001
        base_url="http://testserver",
        follow_redirects=False,
    ) as participant:
        checker = FlowChecker(
            participant,
            "http://testserver",
            "demo",
            ADDRESS,
            mailbox,
            wait=timedelta(seconds=3),
            sleep=sleep,
        )
        return await checker.run()


async def _statuses(site: httpx.AsyncClient) -> list[str]:
    async with AsyncSession(_app(site).state.engine) as session:
        return list((await session.scalars(select(BookingRow.status))).all())


async def _no_sleep(_: float) -> None:
    return None


async def test_a_journey_without_a_meeting_names_the_step_and_cancels_what_it_booked(
    site: httpx.AsyncClient,
) -> None:
    mailbox = _Mailbox(site)

    report = await _run(site, mailbox, _no_sleep)

    assert (report.failed, report.code) == (FlowStep.MEETING, "no_meeting")
    assert report.passed == (FlowStep.SLOT, FlowStep.BOOK, FlowStep.MAIL, FlowStep.CONFIRM)
    assert await _statuses(site) == ["cancelled"]
    assert mailbox.cleared == [ADDRESS]


async def test_a_journey_with_a_meeting_passes_and_leaves_the_slot_free(
    site: httpx.AsyncClient,
) -> None:
    async def worker_makes_the_meeting(_: float) -> None:
        async with AsyncSession(_app(site).state.engine) as session, session.begin():
            await session.execute(
                update(BookingRow).values(
                    video_room_id="room-1", guest_join_url="https://x.webex.com/meet/flow"
                )
            )

    report = await _run(site, _Mailbox(site), worker_makes_the_meeting)

    assert report.ok, report.line()
    assert report.passed == (
        FlowStep.SLOT,
        FlowStep.BOOK,
        FlowStep.MAIL,
        FlowStep.CONFIRM,
        FlowStep.MEETING,
        FlowStep.CANCEL,
    )
    assert report.skipped == (FlowStep.LAUNCH_APP,)  # the join page is not open yet
    assert await _statuses(site) == ["cancelled"]


async def test_a_mail_that_never_arrives_is_the_mail_step(site: httpx.AsyncClient) -> None:
    mailbox = _Mailbox(site, delivers=False)

    report = await _run(site, mailbox, _no_sleep)

    assert (report.failed, report.code) == (FlowStep.MAIL, "no_mail")
    assert mailbox.cleared == [ADDRESS]


async def test_a_gate_that_refuses_the_booking_is_named_by_its_code(
    site: httpx.AsyncClient,
) -> None:
    async with SqlUnitOfWork(_app(site).state.engine).locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_group(replace(group, video_host_email="host@example.org"))

    report = await _run(site, _Mailbox(site), _no_sleep)

    # ADR 0139 step 3: the page offers no times and says so; the run names that, not "no slot".
    assert (report.failed, report.code) == (FlowStep.SLOT, "video_unavailable")


async def test_an_unreachable_environment_is_a_coded_failure_not_a_crash() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as client:
        report = await FlowChecker(
            client, "http://env.test", "demo", ADDRESS, _Quiet(), wait=timedelta(seconds=1)
        ).run()

    assert (report.failed, report.code) == (FlowStep.SLOT, "network_connecterror")


class _Quiet:
    async def management_token(self, address: str) -> str | None:
        return None

    async def clear(self, address: str) -> None:
        return None


async def test_the_test_mailbox_gives_the_token_of_the_newest_mail_and_clears_the_address() -> None:
    seen: list[tuple[str, str]] = []

    def mailpit(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path))
        if request.url.path == "/api/v1/search" and request.method == "GET":
            return httpx.Response(200, json={"messages": [{"ID": "m1"}]})
        if request.url.path == "/api/v1/message/m1":
            return httpx.Response(
                200, json={"Text": "Open https://x.example/b/" + "T" * 43 + " to confirm"}
            )
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mailpit)) as client:
        mailbox = MailpitMailbox(client, "http://mail.test:8025")
        token = await mailbox.management_token(ADDRESS)
        await mailbox.clear(ADDRESS)

    assert token == "T" * 43
    assert ("DELETE", "/api/v1/search") in seen
