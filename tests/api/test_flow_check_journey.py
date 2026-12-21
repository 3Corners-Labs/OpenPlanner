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
from app.domain.flow_check import FlowReport, FlowStep, FlowTarget, Mailbox
from tests.fakes.clock import FixedClock
from tests.fakes.mailbox import FakeMailbox
from tests.support.app_client import app_client
from tests.support.domain import NOW
from tests.support.participant import emailed_token

pytestmark = pytest.mark.video_gate

ADDRESS = "flowcheck@example.org"
ORIGIN = "http://testserver"
TARGET = FlowTarget(ORIGIN, "demo", ADDRESS, "http://mail.test:8025", wait=timedelta(seconds=3))


@pytest.fixture
async def site(demo_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        yield client


def _app(client: httpx.AsyncClient) -> Any:
    return client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001


def _mailbox(site: httpx.AsyncClient, **kwargs: Any) -> FakeMailbox:
    return FakeMailbox(lambda: emailed_token(site), **kwargs)


async def _no_sleep(_: float) -> None:
    return None


async def _run(
    site: httpx.AsyncClient,
    mailbox: Mailbox,
    sleep: Callable[[float], Awaitable[None]] = _no_sleep,
) -> FlowReport:
    async with httpx.AsyncClient(
        transport=site._transport,  # type: ignore[attr-defined]  # noqa: SLF001
        base_url=ORIGIN,
        follow_redirects=False,
    ) as participant:
        return await FlowChecker(participant, mailbox, TARGET, sleep).run()


async def _statuses(site: httpx.AsyncClient) -> list[str]:
    async with AsyncSession(_app(site).state.engine) as session:
        return list((await session.scalars(select(BookingRow.status))).all())


async def test_a_journey_without_a_meeting_names_the_step_and_cancels_what_it_booked(
    site: httpx.AsyncClient,
) -> None:
    mailbox = _mailbox(site)

    report = await _run(site, mailbox)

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

    report = await _run(site, _mailbox(site), worker_makes_the_meeting)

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
    mailbox = _mailbox(site, delivers_from=99)

    report = await _run(site, mailbox)

    assert (report.failed, report.code) == (FlowStep.MAIL, "no_mail")
    assert mailbox.cleared == [ADDRESS]


async def test_a_mail_that_comes_after_the_wait_still_gets_its_booking_cancelled(
    site: httpx.AsyncClient,
) -> None:
    mailbox = _mailbox(site, delivers_from=4)  # three tries find nothing, the tidy-up finds it

    report = await _run(site, mailbox)

    assert (report.failed, report.code) == (FlowStep.MAIL, "no_mail")
    assert await _statuses(site) == ["cancelled"]


async def test_a_mailbox_that_is_down_still_gives_a_report_with_its_code(
    site: httpx.AsyncClient,
) -> None:
    mailbox = _mailbox(site, down=httpx.ConnectError("refused"))

    report = await _run(site, mailbox)

    assert (report.failed, report.code) == (FlowStep.MAIL, "network_connecterror")


async def test_a_gate_that_refuses_the_booking_is_named_by_its_code(
    site: httpx.AsyncClient,
) -> None:
    async with SqlUnitOfWork(_app(site).state.engine).locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_group(replace(group, video_host_email="host@example.org"))

    report = await _run(site, _mailbox(site))

    # ADR 0139 step 3: the page offers no times and says so; the run names that, not "no slot".
    assert (report.failed, report.code) == (FlowStep.SLOT, "video_unavailable")


async def test_an_unreachable_environment_is_a_coded_failure_not_a_crash() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as client:
        report = await FlowChecker(client, FakeMailbox(_none), TARGET).run()

    assert (report.failed, report.code) == (FlowStep.SLOT, "network_connecterror")


async def _none() -> str | None:
    return None


class _Environment:
    """A scripted environment: a join page in ``state`` whose redirect carries ``location``."""

    def __init__(self, *, state: str, location: str, cancel_down: bool = False) -> None:
        self.state, self.location, self.cancel_down = state, location, cancel_down

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/cancel") and self.cancel_down:
            raise httpx.ReadTimeout("slow")
        answers = {
            "/g/demo": httpx.Response(200, text='<button name="start" value="2027-01-04T09:00">'),
            "/g/demo/book": httpx.Response(303),
            "/b/" + "T" * 20: httpx.Response(303, headers={"location": "/b/m/ref?x=1"}),
            "/b/m/ref/confirm": httpx.Response(
                303, headers={"location": "/b/m/ref?status=confirmed"}
            ),
            "/b/m/ref/join": httpx.Response(200, text=f'<h1 data-join-state="{self.state}">'),
            "/b/m/ref/join/go": httpx.Response(303, headers={"location": self.location}),
            "/b/m/ref/cancel": httpx.Response(
                303, headers={"location": "/b/m/ref?status=cancelled"}
            ),
        }
        return answers.get(path, httpx.Response(404))


async def _scripted(environment: _Environment) -> FlowReport:
    target = replace(TARGET, expect_launch_app=True)
    async with httpx.AsyncClient(transport=httpx.MockTransport(environment)) as client:
        return await FlowChecker(client, FakeMailbox(_token), target, _no_sleep).run()


async def _token() -> str | None:
    return "T" * 20


async def test_an_open_join_page_must_keep_launch_app_in_the_redirect() -> None:
    kept = await _scripted(
        _Environment(state="open", location="https://w.example/m?launchApp=true")
    )
    lost = await _scripted(_Environment(state="open", location="https://w.example/m"))

    assert kept.ok, kept.line()
    assert FlowStep.LAUNCH_APP in kept.passed
    assert (lost.failed, lost.code) == (FlowStep.LAUNCH_APP, "launch_app_missing")


async def test_a_failure_while_cancelling_is_reported_as_the_cancel_step() -> None:
    report = await _scripted(_Environment(state="too_early", location="", cancel_down=True))

    assert (report.failed, report.code) == (FlowStep.CANCEL, "network_readtimeout")
    assert report.skipped == (FlowStep.LAUNCH_APP,)


def _mailpit(messages: list[dict[str, Any]], texts: dict[str, str], seen: list[Any]) -> Callable:
    def answer(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.content))
        if request.url.path == "/api/v1/search":
            return httpx.Response(200, json={"messages": messages})
        if request.url.path.startswith("/api/v1/message/"):
            return httpx.Response(200, json={"Text": texts[request.url.path.rsplit("/", 1)[1]]})
        return httpx.Response(200, json={})

    return answer


async def test_the_test_mailbox_reads_only_exact_recipients_and_our_own_links() -> None:
    link = ORIGIN + "/b/" + "T" * 43
    messages = [
        {"ID": "other", "To": [{"Address": "xflowcheck@example.org"}]},
        {"ID": "ours", "To": [{"Address": "FlowCheck@Example.org"}]},
    ]
    texts = {"ours": f"Open {link} to confirm", "other": "https://x.example/b/" + "S" * 43}
    seen: list[Any] = []

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_mailpit(messages, texts, seen))
    ) as c:
        mailbox = MailpitMailbox(c, "http://mail.test:8025", ORIGIN)
        token = await mailbox.management_token(ADDRESS)
        await mailbox.clear(ADDRESS)

    assert token == "T" * 43
    [(method, path, body)] = [s for s in seen if s[0] == "DELETE"]
    assert (method, path, body) == ("DELETE", "/api/v1/messages", b'{"IDs":["ours"]}')


async def test_a_mailbox_that_refuses_the_delete_says_so() -> None:
    messages = [{"ID": "ours", "To": [{"Address": ADDRESS}]}]

    def refuse(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            return httpx.Response(500)
        return httpx.Response(200, json={"messages": messages})

    async with httpx.AsyncClient(transport=httpx.MockTransport(refuse)) as c:
        with pytest.raises(httpx.HTTPStatusError):
            await MailpitMailbox(c, "http://mail.test:8025", ORIGIN).clear(ADDRESS)


async def test_a_link_of_another_origin_is_not_a_link_of_ours() -> None:
    messages = [{"ID": "ours", "To": [{"Address": ADDRESS}]}]
    texts = {"ours": "Open https://elsewhere.example/b/" + "T" * 43}

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mailpit(messages, texts, []))) as c:
        token = await MailpitMailbox(c, "http://mail.test:8025", ORIGIN).management_token(ADDRESS)

    assert token is None
