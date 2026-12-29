"""The participant's trial call on Webex (ADR 0071): page, opening, the way in, and its limits."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta

import httpx
import pytest

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.integrations import Integrations
from app.config import Settings
from app.domain.ports import IntegrationError
from app.domain.scheduling import JoinClient
from app.web.security_policy import SCRIPT_CSP, VIDEO_CSP
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeDispatcher, FakeVideo, webex_cc
from tests.support.app_client import app_client
from tests.support.domain import NOW
from tests.support.instruction import store_instruction
from tests.support.participant import (
    ADA,
    FRIDAY_0900,
    SAME_ORIGIN,
    confirm_newest,
    emailed_token,
    open_link,
)

HOST = "host@example.nl"


async def _configure(database_url: str, **changes: object) -> None:
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_group(replace(group, **changes))
    await engine.dispose()


class Site:
    def __init__(self, client: httpx.AsyncClient, clock: FixedClock, video: FakeVideo) -> None:
        self.client, self.clock, self.video = client, clock, video
        self.token = ""
        self.base = ""  # the page without a credential, once the link is opened (ADR 0093)

    async def booked(self, *, confirm: bool = True) -> "Site":
        """Book, then confirm by the emailed link (ADR 0056), as a participant does."""
        await self.client.post(
            "/g/demo/book", data={"start": FRIDAY_0900, **ADA}, headers=SAME_ORIGIN
        )
        self.token = await (confirm_newest if confirm else emailed_token)(self.client)
        self.base = await open_link(self.client, self.token)
        return self

    async def open(self) -> httpx.Response:
        return await self.client.post(f"{self.base}/test", headers=SAME_ORIGIN)


@pytest.fixture
async def site(demo_settings: Settings) -> AsyncIterator[Site]:
    await _configure(demo_settings.database_url, video_host_email=HOST)
    clock, video = FixedClock(NOW), FakeVideo()
    async with app_client(
        demo_settings, clock, Integrations(None, video, webex_cc(FakeDispatcher()))
    ) as c:
        yield await Site(c, clock, video).booked()


async def test_the_page_explains_and_offers_to_open_a_real_webex_meeting(site: Site) -> None:
    response = await site.client.get(f"{site.base}/test")

    assert response.status_code == 200
    text = response.text
    assert "<h1>Proefgesprek</h1>" in text
    assert "echte Webex-vergadering" in text
    assert "Er komt niemand van het team binnen" in text
    assert f'action="{site.base}/test"' in text
    assert "Proefgesprek openen" in text
    assert "Het proefgesprek blijft 30 minuten open." in text
    assert site.video.created == []  # looking creates nothing at Webex


async def test_opening_schedules_the_hosts_meeting_and_shows_the_way_in(site: Site) -> None:
    response = await site.open()
    page = await site.client.get(f"{site.base}/test")

    assert response.status_code == 303
    assert response.headers["location"] == f"{site.base}/test"
    request = site.video.created[0]
    assert (request.title, request.host_email, request.join_before_host) == (
        "Proefgesprek Demo: videogesprek",
        HOST,
        True,
    )
    assert "Uw proefgesprek staat open tot 09:30." in page.text
    assert f'href="{site.base}/test/go"' in page.text
    assert "Proefgesprekken die u nog kunt openen: 2." in page.text


async def test_the_way_in_leads_to_the_meeting_only_while_it_is_open(site: Site) -> None:
    await site.open()

    during = await site.client.get(f"{site.base}/test/go")
    site.clock.advance(timedelta(minutes=31))
    after = await site.client.get(f"{site.base}/test/go")

    assert during.status_code == 303
    assert during.headers["location"] == "https://site.webex.com/m/1?launchApp=true"
    assert after.headers["location"] == f"{site.base}/test"


async def test_opening_needs_a_same_origin_post(site: Site) -> None:
    response = await site.client.post(
        f"{site.base}/test",
        headers={"origin": "http://evil.example", "sec-fetch-site": "cross-site"},
    )

    assert response.status_code in (400, 403)
    assert site.video.created == []


async def test_the_limit_is_told_to_the_participant(site: Site) -> None:
    for _ in range(3):
        await site.open()
        site.clock.advance(timedelta(minutes=31))

    await site.open()
    page = await site.client.get(f"{site.base}/test")

    assert len(site.video.created) == 3
    assert "U heeft het aantal proefgesprekken voor deze afspraak gebruikt." in page.text
    assert "Proefgesprek openen" not in page.text


async def test_a_refusal_by_webex_is_shown_kindly_and_leaves_the_appointment_alone(
    site: Site,
) -> None:
    site.video.error = IntegrationError("rejected_400", retryable=False, reason="not allowed")

    response = await site.open()
    manage = await site.client.get(await open_link(site.client, site.token))

    assert response.status_code == 503
    assert "Het proefgesprek openen lukt nu niet." in response.text
    assert "not allowed" not in response.text  # the reason is for admins, on the timeline
    assert "Bevestigd" in manage.text


async def test_the_page_is_in_english_on_request(site: Site) -> None:
    text = (await site.client.get(f"{site.base}/test", params={"lang": "en"})).text

    assert "<h1>Trial call</h1>" in text
    assert "Open trial call" in text


async def test_a_group_without_the_switch_offers_no_trial_call(
    demo_settings: Settings,
) -> None:
    await _configure(demo_settings.database_url, video_host_email=HOST, trial_call_enabled=False)
    video = FakeVideo()
    async with app_client(
        demo_settings, FixedClock(NOW), Integrations(None, video, webex_cc(FakeDispatcher()))
    ) as client:
        site = await Site(client, FixedClock(NOW), video).booked()
        page = await client.get(f"{site.base}/test")
        manage = await client.get(await open_link(client, site.token))
        await site.open()

    assert "Voor deze afspraak is geen proefgesprek beschikbaar." in page.text
    assert f"{site.base}/test" not in manage.text
    assert video.created == []


async def test_the_booking_and_join_pages_link_to_the_trial_call(site: Site) -> None:
    base = await open_link(site.client, site.token)
    manage = await site.client.get(base)
    early = await site.client.get(f"{site.base}/join")  # long before the appointment

    assert f'href="{base}/test"' in manage.text
    assert "Uw verbinding vooraf uitproberen" in manage.text
    assert f'href="{site.base}/test"' in early.text
    assert "Liever eerst uw verbinding uitproberen?" in early.text


async def test_an_unknown_token_is_a_404(site: Site) -> None:
    for path in ("/b/unknown/test", "/b/unknown/test/go"):
        assert (await site.client.get(path)).status_code == 404
    assert (await site.client.post("/b/unknown/test", headers=SAME_ORIGIN)).status_code == 404


async def test_a_reference_without_the_cookie_is_refused_whatever_the_booking(
    site: Site, demo_settings: Settings
) -> None:
    """ADR 0093: the page under the reference needs the cookie, and does not say if it exists."""
    async with app_client(demo_settings, FixedClock(NOW)) as other:
        known = await other.get(f"{site.base}/test")
        post = await other.post(f"{site.base}/test", headers=SAME_ORIGIN)
        unknown = await other.get("/b/m/not-a-reference/test")

    assert (known.status_code, post.status_code, unknown.status_code) == (403, 403, 403)
    assert known.text == unknown.text
    assert site.video.created == []


async def test_a_booking_that_awaits_confirmation_has_no_trial_call(site: Site) -> None:
    """ADR 0056: the address is not verified yet, so no Webex meeting is made for it."""
    await site.client.post(
        "/g/demo/book",
        data={"start": "2026-01-02T08:30:00Z", **{**ADA, "email": "b@example.org"}},
        headers=SAME_ORIGIN,
    )
    pending = await emailed_token(site.client)

    pending_base = await open_link(site.client, pending)
    page = await site.client.get(f"{pending_base}/test")
    opened = await site.client.post(f"{pending_base}/test", headers=SAME_ORIGIN)

    assert page.status_code == 200
    assert "Proefgesprek openen" not in page.text
    assert opened.status_code == 303
    assert site.video.created == []


async def test_the_trial_page_follows_the_groups_join_client(
    site: Site, demo_settings: Settings
) -> None:
    browser = (await site.client.get(f"{site.base}/test")).text
    await _configure(demo_settings.database_url, join_client=JoinClient.CHOICE)
    choice = (await site.client.get(f"{site.base}/test")).text
    await site.open()
    go = await site.client.get(f"{site.base}/test/go")

    assert "Deelnemen via deze browser" not in browser
    assert "Deelnemen via deze browser" in choice
    assert go.headers["location"] == "https://site.webex.com/m/1"


async def test_without_webex_a_new_trial_call_cannot_open_but_an_open_one_keeps_its_way_in(
    site: Site, demo_settings: Settings
) -> None:
    await site.open()  # opened while Webex was there
    async with app_client(
        demo_settings, FixedClock(NOW), Integrations(None, None, webex_cc(FakeDispatcher()))
    ) as client:
        base = await open_link(client, site.token)
        page = await client.get(f"{base}/test")
        way_in = await client.get(f"{base}/test/go")

    assert "Naar het proefgesprek" in page.text
    assert way_in.status_code == 303
    assert way_in.headers["location"].startswith("https://site.webex.com/m/")

    await _configure(demo_settings.database_url, trial_calls_per_booking=1)
    async with app_client(
        demo_settings,
        FixedClock(NOW + timedelta(hours=1)),
        Integrations(None, None, webex_cc(FakeDispatcher())),
    ) as client:
        later = await client.get(f"{await open_link(client, site.token)}/test")

    assert "Proefgesprek openen" not in later.text  # nothing new can be opened without Webex


@pytest.fixture
async def separate(demo_settings: Settings) -> AsyncIterator[Site]:
    """An organisation that holds its trial calls on an account of their own (ADR 0164)."""
    await _configure(demo_settings.database_url, video_host_email=HOST, trial_calls_per_booking=2)
    settings = demo_settings.model_copy(
        update={"trial_call_host_email": "trial@example.nl", "trial_call_site": "trial.webex.com"}
    )
    clock, video = FixedClock(NOW), FakeVideo()
    async with app_client(
        settings, clock, Integrations(None, video, webex_cc(FakeDispatcher()))
    ) as c:
        yield await Site(c, clock, video).booked()


async def test_the_page_says_that_the_trial_call_is_apart_from_the_appointment(
    separate: Site,
) -> None:
    page = (await separate.client.get(f"{separate.base}/test")).text

    assert "apart van uw afspraak" in page
    assert "op dezelfde plek" not in page
    assert "trial@example.nl" not in page  # the account is no participant's business


async def test_a_participant_who_dropped_out_can_open_a_new_trial_call(separate: Site) -> None:
    await separate.open()
    request = separate.video.created[0]
    assert (request.host_email, request.site_url) == ("trial@example.nl", "trial.webex.com")
    page = (await separate.client.get(f"{separate.base}/test")).text
    assert "gaat op slot zodra u binnen bent" in page
    assert '<input type="hidden" name="again" value="true">' in page

    answer = await separate.client.post(
        f"{separate.base}/test", data={"again": "true"}, headers=SAME_ORIGIN
    )

    assert answer.status_code == 303
    assert len(separate.video.created) == 2
    last = (await separate.client.get(f"{separate.base}/test")).text
    assert 'name="again"' not in last  # the limit per appointment counts these too
    assert "het laatste proefgesprek voor deze afspraak" in last


async def test_the_groups_own_host_offers_no_second_trial_call_while_one_is_open(
    site: Site,
) -> None:
    await site.open()

    assert 'name="again"' not in (await site.client.get(f"{site.base}/test")).text


async def test_the_page_shows_the_organisations_instruction_video_before_the_trial_call(
    site: Site, demo_settings: Settings
) -> None:
    before = await site.client.get(f"{site.base}/test?lang=nl")
    assert "<video" not in before.text
    assert before.headers["content-security-policy"] == SCRIPT_CSP

    await store_instruction(demo_settings.database_url)
    response = await site.client.get(f"{site.base}/test?lang=nl")

    page = response.text
    assert 'src="/o/demo/instruction/nl/video?v=' in page
    assert page.index("<video") < page.index("Proefgesprek openen")
    assert "autoplay" not in page
    assert "<p>Zet eerst uw camera aan.</p>" in page
    assert response.headers["content-security-policy"] == VIDEO_CSP


async def test_no_video_where_no_trial_call_is_on_offer(
    site: Site, demo_settings: Settings
) -> None:
    await store_instruction(demo_settings.database_url)
    await _configure(demo_settings.database_url, trial_call_enabled=False)

    assert "<video" not in (await site.client.get(f"{site.base}/test?lang=nl")).text
