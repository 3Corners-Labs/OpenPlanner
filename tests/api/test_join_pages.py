"""The participant's join page (ADR 0017): time window, redirect to Webex, timeline entry."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.config import Settings
from app.domain.booking import MeetingRef
from app.domain.calls import EventKind
from app.domain.scheduling import JoinClient
from app.domain.tokens import hash_token
from tests.fakes.clock import FixedClock
from tests.support.app_client import app_client
from tests.support.domain import NOW
from tests.support.participant import FRIDAY_0900, open_link
from tests.support.participant import booked as book_and_confirm

START = datetime.fromisoformat(FRIDAY_0900.replace("Z", "+00:00"))
LINK = "https://site.webex.com/site/j.php?MTID=m123"
BROWSER_LINK = LINK + "&launchApp=true"


async def _wire(database_url: str, token_booking: int | None = None, link: str = LINK) -> None:
    engine = create_engine(database_url)
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_group(replace(group, video_host_email="host@example.nl"))
        if token_booking is not None:
            await tx.save_meeting(token_booking, MeetingRef("meeting-1", link), connection=None)
    await engine.dispose()


async def _set_client(database_url: str, client: JoinClient) -> None:
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_group(replace(group, join_client=client))
    await engine.dispose()


async def _details(database_url: str, booking_id: int, kind: EventKind) -> list[str]:
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        events = await tx.get_booking_events(booking_id)
    await engine.dispose()
    return [e.detail for e in events if e.kind is kind]


async def _events(database_url: str, booking_id: int) -> list[EventKind]:
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        events = await tx.get_booking_events(booking_id)
    await engine.dispose()
    return [e.kind for e in events]


@pytest.fixture
async def booked(demo_settings: Settings) -> tuple[str, int, Settings]:
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        token = await book_and_confirm(client)
    engine = create_engine(demo_settings.database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        booking = await tx.get_booking_by_token_hash(hash_token(token))
    await engine.dispose()
    assert booking is not None and booking.id is not None  # noqa: PT018
    return token, booking.id, demo_settings


async def test_no_join_button_without_video(booked: tuple[str, int, Settings]) -> None:
    token, _, settings = booked
    async with app_client(settings, FixedClock(NOW)) as client:
        base = await open_link(client, token)
        manage = (await client.get(base)).text
        join = (await client.get(f"{base}/join")).text

    assert f'href="{base}/join"' not in manage
    assert "wordt klaargezet" in join  # no meeting yet


async def test_page_waits_until_fifteen_minutes_before(booked: tuple[str, int, Settings]) -> None:
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)

    async with app_client(settings, FixedClock(START - timedelta(minutes=30))) as client:
        base = await open_link(client, token)
        early = await client.get(f"{base}/join")
        manage = (await client.get(base)).text
        go = await client.get(f"{base}/join/go")

    assert "http-equiv" not in early.text  # no automatic reload (WCAG 2.2.1)
    assert f'href="{base}/join">Status verversen' in early.text
    assert "U kunt deelnemen vanaf 08:45" in early.text
    assert f'href="{base}/join"' in manage
    assert go.headers["location"] == f"{base}/join"
    assert await _events(settings.database_url, booking_id) == []


async def test_open_page_sends_the_participant_to_webex(booked: tuple[str, int, Settings]) -> None:
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        page = await client.get(f"{base}/join")
        go = await client.get(f"{base}/join/go")

    assert f'href="{base}/join/go"' in page.text
    assert "Status verversen" not in page.text
    assert "wachtruimte" in page.text
    assert go.status_code == 303
    assert go.headers["location"] == BROWSER_LINK  # the group's default: the web app (ADR 0075)
    assert await _events(settings.database_url, booking_id) == [
        EventKind.JOIN_PAGE_OPENED,
        EventKind.JOIN_CLICKED,
    ]


async def test_a_group_that_keeps_webexs_choice_gets_the_stored_link(
    booked: tuple[str, int, Settings],
) -> None:
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)
    await _set_client(settings.database_url, JoinClient.CHOICE)

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        go = await client.get(f"{base}/join/go")

    assert go.headers["location"] == LINK


async def test_the_page_tells_what_the_participant_will_see_per_client(
    booked: tuple[str, int, Settings],
) -> None:
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        browser = (await client.get(f"{base}/join")).text
    await _set_client(settings.database_url, JoinClient.CHOICE)
    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        choice = (await client.get(f"{base}/join")).text

    assert "Het gesprek opent in uw browser" in browser
    assert "Deelnemen via deze browser" not in browser
    assert "Deelnemen via deze browser" in choice
    assert "Het gesprek opent in uw browser" not in choice
    assert "telefoon of tablet" in browser
    assert "telefoon of tablet" in choice


async def test_closed_after_the_call(booked: tuple[str, int, Settings]) -> None:
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)

    async with app_client(settings, FixedClock(START + timedelta(hours=2))) as client:
        base = await open_link(client, token)
        page = (await client.get(f"{base}/join")).text

    assert "Dit gesprek is voorbij" in page


async def test_never_redirects_to_a_non_https_link(booked: tuple[str, int, Settings]) -> None:
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id, link="javascript:alert(1)")

    async with app_client(settings, FixedClock(START)) as client:
        base = await open_link(client, token)
        go = await client.get(f"{base}/join/go")

    assert go.headers["location"] == f"{base}/join"


async def test_unknown_token_is_a_404(demo_settings: Settings) -> None:
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        assert (await client.get("/b/not-a-token/join")).status_code == 404  # the old link
        assert (await client.get("/b/m/not-a-reference/join")).status_code == 403  # no cookie


@pytest.mark.parametrize("client", list(JoinClient))
async def test_the_click_says_which_page_the_participant_was_sent_to(
    booked: tuple[str, int, Settings], client: JoinClient
) -> None:
    """Without it "I saw the app question" cannot be told from a link that lost its parameter."""
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)
    await _set_client(settings.database_url, client)

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as http:
        base = await open_link(http, token)
        await http.get(f"{base}/join/go")

    # An embedded group acts as the default while the platform switch is off (ADR 0123 step 6a):
    # the click was a redirect to the web app, and the event says so.
    sent = JoinClient.BROWSER if client is JoinClient.EMBEDDED else client
    assert await _details(settings.database_url, booking_id, EventKind.JOIN_CLICKED) == [sent.value]


async def _end(database_url: str, booking_id: int) -> datetime:
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        booking = await tx.get_booking(booking_id)
    await engine.dispose()
    assert booking is not None
    return booking.end


async def test_the_page_polls_until_the_meeting_is_ready(
    booked: tuple[str, int, Settings],
) -> None:
    """The participant no longer presses Refresh: the fragment brings the button (ADR 0072)."""
    token, booking_id, settings = booked
    await _wire(settings.database_url)  # no meeting yet

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        page = (await client.get(f"{base}/join")).text
        poll = page.split('data-poll="', 1)[1].split('"', 1)[0].replace("&amp;", "&")
        unchanged = await client.get(poll)
        await _wire(settings.database_url, booking_id)
        changed = await client.get(poll)

    assert poll.startswith(f"{base}/join/status?seen=")
    assert "live-region.js" in page
    assert "wordt klaargezet" in page
    assert unchanged.status_code == 204
    assert changed.status_code == 200
    assert f'href="{base}/join/go"' in changed.text
    assert "data-poll=" not in changed.text  # the state is final: the poller stops
    assert "Het videogesprek staat klaar" in changed.text
    assert await _events(settings.database_url, booking_id) == [EventKind.JOIN_PAGE_OPENED]


async def test_an_open_page_does_not_poll(booked: tuple[str, int, Settings]) -> None:
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        page = (await client.get(f"{base}/join")).text

    assert "data-poll=" not in page
    assert "live-region.js" not in page


@pytest.mark.parametrize(
    ("minutes", "after", "open_"), [(5, 5, True), (5, 6, False), (0, 1, False)]
)
async def test_the_links_close_the_set_minutes_after_the_end(
    booked: tuple[str, int, Settings], minutes: int, after: int, open_: bool
) -> None:
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)
    end = await _end(settings.database_url, booking_id)
    current = settings.model_copy(update={"join_closes_after_minutes": minutes})

    async with app_client(current, FixedClock(end + timedelta(minutes=after))) as client:
        base = await open_link(client, token)
        page = (await client.get(f"{base}/join")).text
        go = await client.get(f"{base}/join/go")

    assert ("Dit gesprek is voorbij" in page) is not open_
    assert (go.headers["location"] == BROWSER_LINK) is open_


async def test_the_status_fragment_needs_the_participants_session(demo_settings: Settings) -> None:
    async with app_client(demo_settings, FixedClock(NOW)) as client:
        assert (await client.get("/b/m/not-a-reference/join/status")).status_code == 403


async def test_the_swapped_fragment_keeps_the_organisations_words(
    booked: tuple[str, int, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fragment is rendered in the organisation's wording, as the page around it is."""
    monkeypatch.setattr("app.adapters.db.text_overrides.REFRESH_SECONDS", 0.0)
    token, booking_id, settings = booked
    await _wire(settings.database_url)
    engine = create_engine(settings.database_url)
    async with SqlUnitOfWork(engine).locked() as tx:
        group = await tx.get_group("demo")
        assert group is not None
        await tx.save_organisation_text(group.organisation_id, "nl", "term.agent", "behandelaar")
    await engine.dispose()

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        page = (await client.get(f"{base}/join")).text
        poll = page.split('data-poll="', 1)[1].split('"', 1)[0].replace("&amp;", "&")
        await _wire(settings.database_url, booking_id)
        fragment = (await client.get(poll)).text

    assert "Uw behandelaar laat u binnen" in fragment


async def test_a_poll_of_a_page_that_shows_the_open_call_records_nothing(
    booked: tuple[str, int, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A repeated or late poll answers 204 and adds no second "page opened" to the timeline."""
    token, booking_id, settings = booked
    await _wire(settings.database_url, booking_id)
    monkeypatch.setattr("app.api.join_pages.key", lambda *_: "shown")  # the page's key, known

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        page = await client.get(f"{base}/join")
        again = await client.get(f"{base}/join/status?seen=shown")

    assert page.status_code == 200
    assert again.status_code == 204
    assert await _events(settings.database_url, booking_id) == [EventKind.JOIN_PAGE_OPENED]


async def test_a_waiting_page_gets_the_organisations_new_words_by_polling(
    booked: tuple[str, int, Settings], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A changed sentence changes the key, so an open page polls it in without a reload."""
    monkeypatch.setattr("app.adapters.db.text_overrides.REFRESH_SECONDS", 0.0)
    token, _, settings = booked
    await _wire(settings.database_url)  # no meeting yet: the page polls

    async with app_client(settings, FixedClock(START - timedelta(minutes=5))) as client:
        base = await open_link(client, token)
        page = (await client.get(f"{base}/join")).text
        poll = page.split('data-poll="', 1)[1].split('"', 1)[0].replace("&amp;", "&")
        engine = create_engine(settings.database_url)
        async with SqlUnitOfWork(engine).locked() as tx:
            group = await tx.get_group("demo")
            assert group is not None
            await tx.save_organisation_text(
                group.organisation_id, "nl", "join.preparing", "Even geduld, het gesprek komt."
            )
        await engine.dispose()
        changed = await client.get(poll)

    assert changed.status_code == 200
    assert "Even geduld, het gesprek komt." in changed.text
