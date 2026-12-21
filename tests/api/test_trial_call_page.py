"""The test call in the call page (ADR 0136) and its abuse cases.

For a service that uses the call page the trial call is a test call in the page: no meeting, no
token, no host, no count; the page shows the device check and the echo test. Each case of the
threat model's flow section for this step has a test here: a service that did not choose the page,
the switch off, no session, another browser, a test call that is not on offer, and the words that
never name the video platform. A service that did not choose the page keeps its trial meeting as
before (``tests/api/test_trial_pages.py``).
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.adapters.db.models import BookingRow
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.integrations import Integrations
from app.config import Settings
from app.domain.calls import EventKind
from app.domain.instruction import InstructionKind
from app.domain.scheduling import JoinClient
from app.web.security_policy import CALL_CSP
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeDispatcher, FakeVideo, webex_cc
from tests.support.app_client import app_client
from tests.support.call_page import Page, names_the_supplier, set_group
from tests.support.domain import NOW
from tests.support.instruction import store_instruction
from tests.support.participant import SAME_ORIGIN, book, confirm_newest, open_link

HOST = "host@example.nl"


@dataclass
class Site:
    """The app with a confirmed booking of Ada in the demo group and a fake video provider."""

    client: httpx.AsyncClient
    video: FakeVideo
    clock: FixedClock
    base: str

    async def open_trial(self) -> httpx.Response:
        """Open the trial call as the trial page's form does."""
        return await self.client.post(f"{self.base}/test", headers=SAME_ORIGIN)

    def stranger(self) -> httpx.AsyncClient:
        """A browser without the participant's cookie."""
        return httpx.AsyncClient(
            transport=self.client._transport,  # type: ignore[attr-defined]  # noqa: SLF001
            base_url="http://testserver",
        )


async def _site(settings: Settings, *, client: JoinClient) -> AsyncIterator[Site]:
    clock, video = FixedClock(NOW), FakeVideo()
    async with app_client(
        settings, clock, Integrations(None, video, webex_cc(FakeDispatcher()))
    ) as http:
        await set_group(http, "demo", video_host_email=HOST, join_client=client)
        assert (await book(http)).status_code == 303
        base = await open_link(http, await confirm_newest(http))
        yield Site(http, video, clock, base)


@pytest.fixture
def call_settings(demo_settings: Settings) -> Settings:
    """The demo installation with the call page switched on."""
    return demo_settings.model_copy(update={"embedded_call_enabled": True})


@pytest.fixture
async def site(call_settings: Settings) -> AsyncIterator[Site]:
    """A service that uses the call page, its trial call not yet opened."""
    async for each in _site(call_settings, client=JoinClient.EMBEDDED):
        yield each


async def test_the_test_call_is_the_call_page_without_a_meeting_and_with_the_pages_policy(
    site: Site,
) -> None:
    page = await site.client.get(f"{site.base}/test/call")

    assert page.status_code == 200
    assert page.headers["content-security-policy"] == CALL_CSP
    assert page.headers["cache-control"] == "no-store"
    view = Page(page.text)
    root = view.element("data-call")
    assert root.attrs["data-call-token-url"] == ""  # nothing is joined from the test call
    assert root.attrs["data-call-staff-url"] == ""
    assert "data-call-sdk" not in root.attrs  # no file of the video platform, ever
    assert view.visible_headings() == ["Proefgesprek"]
    assert "Wanneer" not in view.state("start").text()  # no appointment time
    assert site.video.created == []
    assert site.video.guests == []
    # The way back is the trial page, not the appointment's join page.
    assert f'href="{site.base}/test"' in page.text
    assert f'href="{site.base}/join"' not in page.text


async def test_the_test_call_shows_the_echo_test_where_the_appointment_shows_the_join_button(
    site: Site,
) -> None:
    page = (await site.client.get(f"{site.base}/test/call?lang=en")).text

    assert 'data-call-echo-seconds="5"' in page
    for step in ("idle", "recording", "playing", "question", "heard", "trouble", "unsupported"):
        assert f'data-call-echo-step="{step}"' in page
    assert "call-echo.js" in page
    assert "Record and play back" in page
    assert "Join the call" not in page  # the one button that joins is not shown
    appointment = (await site.client.get(f"{site.base}/call?lang=en")).text
    assert "data-call-echo" not in appointment
    assert "call-echo.js" not in appointment


async def test_the_echo_length_is_the_organisations_setting(call_settings: Settings) -> None:
    longer = call_settings.model_copy(update={"test_call_echo_seconds": 8})
    async for each in _site(longer, client=JoinClient.EMBEDDED):
        page = (await each.client.get(f"{each.base}/test/call")).text

        assert 'data-call-echo-seconds="8"' in page


async def test_the_trial_page_leads_to_the_test_call_and_never_names_the_platform(
    site: Site,
) -> None:
    trial = await site.client.get(f"{site.base}/test?lang=en")
    page = await site.client.get(f"{site.base}/test/call?lang=en")

    assert f'href="{site.base}/test/call"' in trial.text
    assert f'href="{site.base}/test/go"' not in trial.text
    assert 'method="post"' not in trial.text  # nothing to open
    assert not names_the_supplier(trial.text)
    assert not names_the_supplier(page.text)
    assert "nothing to install" in trial.text
    assert trial.headers["content-security-policy"] != CALL_CSP  # the trial page is no call page


async def test_posting_to_the_trial_page_makes_no_meeting_for_such_a_service(site: Site) -> None:
    response = await site.open_trial()

    assert response.status_code == 303
    assert site.video.created == []


async def test_a_trial_call_of_a_service_that_did_not_choose_the_page_keeps_the_meeting(
    call_settings: Settings,
) -> None:
    async for each in _site(call_settings, client=JoinClient.BROWSER):
        await each.open_trial()

        assert [r.chat_enabled for r in each.video.created] == [True]
        trial = await each.client.get(f"{each.base}/test")
        assert f'href="{each.base}/test/go"' in trial.text
        assert "Webex" in trial.text  # the words of a service that stays on the platform's page


async def test_opening_the_test_call_is_recorded_once_on_the_timeline(site: Site) -> None:
    for _ in range(3):  # a reload loop adds no row: once per booking
        await site.client.get(f"{site.base}/test/call")

    app: Any = site.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    async with app.state.engine.connect() as conn:
        booking_id = int((await conn.execute(select(BookingRow.id))).scalars().all()[-1])
    async with SqlUnitOfWork(app.state.engine).read() as tx:
        events = await tx.get_booking_events(booking_id)
    joined = [e for e in events if e.kind is EventKind.TRIAL_JOINED]
    assert [e.detail for e in joined] == ["own_page"]


async def test_the_page_sends_the_participant_back_when_the_test_call_is_off(
    call_settings: Settings,
) -> None:
    async for each in _site(call_settings, client=JoinClient.EMBEDDED):
        await set_group(each.client, "demo", trial_call_enabled=False)

        page = await each.client.get(f"{each.base}/test/call")

        assert page.status_code == 303
        assert page.headers["location"] == f"{each.base}/test"


async def test_there_is_no_token_route_for_the_test_call(site: Site) -> None:
    token = await site.client.post(f"{site.base}/test/call/token", headers=SAME_ORIGIN)

    assert token.status_code in (404, 405)
    assert site.video.guests == []


async def test_without_the_participants_session_nothing_is_shown(site: Site) -> None:
    async with site.stranger() as stranger:
        page = await stranger.get(f"{site.base}/test/call")

    assert page.status_code == 403
    assert "data-call-echo" not in page.text


async def test_a_service_that_did_not_choose_the_page_has_no_test_call_page(
    call_settings: Settings,
) -> None:
    async for each in _site(call_settings, client=JoinClient.CHOICE):
        page = await each.client.get(f"{each.base}/test/call")

        assert page.status_code == 404


async def test_the_switch_off_closes_the_test_call_page_too(demo_settings: Settings) -> None:
    off = demo_settings.model_copy(update={"embedded_call_enabled": False})
    async for each in _site(off, client=JoinClient.EMBEDDED):
        response = await each.client.get(f"{each.base}/test/call")

        assert response.status_code == 404
        # With the switch off a held ``embedded`` is the redirect again: the trial is a meeting.
        trial = await each.client.get(f"{each.base}/test")
        assert 'method="post"' in trial.text
        assert f'href="{each.base}/test/call"' not in trial.text


async def test_the_way_around_the_test_call_leads_to_the_test_call(site: Site) -> None:
    around = await site.client.get(f"{site.base}/test/go")

    assert around.headers["location"] == f"{site.base}/test/call"


async def test_the_way_around_keeps_the_language_of_the_link(site: Site) -> None:
    around = await site.client.get(f"{site.base}/test/go?lang=nl")
    odd = await site.client.get(f"{site.base}/test/go?lang=x%22y")

    assert around.headers["location"] == f"{site.base}/test/call?lang=nl"
    assert odd.headers["location"] == f"{site.base}/test/call"  # only a well-formed language


async def test_the_test_calls_back_link_says_where_it_leads(site: Site) -> None:
    """The back link says where it leads (2.4.4): the trial page, never the appointment."""
    english = (await site.client.get(f"{site.base}/test/call?lang=en")).text
    dutch = (await site.client.get(f"{site.base}/test/call?lang=nl")).text

    for text, back in (
        (english, "Back to the trial call page"),
        (dutch, "Terug naar de proefgesprekpagina"),
    ):
        assert f'href="{site.base}/test">{back}</a>' in text
        assert "Back to your appointment" not in text
        assert "Terug naar uw afspraak" not in text


async def test_without_an_instruction_the_page_shows_only_its_own_text(site: Site) -> None:
    page = (await site.client.get(f"{site.base}/test/call?lang=nl")).text

    assert "call-instruction" not in page
    assert "<video" not in page.split('data-call-state="start"')[1].split("</section>")[0]


async def test_a_complete_instruction_shows_the_video_with_captions_and_the_transcript(
    site: Site, call_settings: Settings
) -> None:
    await store_instruction(call_settings.database_url)

    nl = (await site.client.get(f"{site.base}/test/call?lang=nl")).text
    start = nl.split('data-call-state="start"')[1].split("</section>")[0]

    assert 'src="/o/demo/instruction/nl/video?v=' in start
    assert "autoplay" not in start  # a video never starts by itself
    assert " controls" in start
    assert 'kind="captions" src="/o/demo/instruction/nl/captions?v=' in start
    assert 'srclang="nl"' in start
    assert " default>" in start  # the captions are on
    assert "<p>Zet eerst uw camera aan.</p>" in start  # the same words as text
    assert "<p>Zeg daarna iets tegen de microfoon.</p>" in start
    assert not names_the_supplier(nl)
    assert (await site.client.get(f"{site.base}/test/call?lang=nl")).headers[
        "content-security-policy"
    ] == CALL_CSP  # the same policy: the files are of our own origin


async def test_the_instruction_is_shown_only_in_the_language_it_was_made_for(
    site: Site, call_settings: Settings
) -> None:
    await store_instruction(call_settings.database_url, "nl")

    english = (await site.client.get(f"{site.base}/test/call?lang=en")).text

    assert "call-instruction" not in english  # the English page has its own text only


async def test_a_video_without_captions_or_transcript_is_not_shown(
    site: Site, call_settings: Settings
) -> None:
    kinds = (InstructionKind.VIDEO, InstructionKind.CAPTIONS)
    await store_instruction(call_settings.database_url, "nl", kinds)

    page = (await site.client.get(f"{site.base}/test/call?lang=nl")).text

    assert "call-instruction" not in page
    assert "/instruction/" not in page
