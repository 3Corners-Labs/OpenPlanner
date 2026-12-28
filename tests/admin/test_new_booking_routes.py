"""Review new bookings and cancel the chosen ones together (ADR 0160 step 2)."""

import re
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.admin import new_booking_routes
from app.domain.booking import BookingStatus, ChangeReason
from app.domain.services import BookingService, ContactInput
from tests.support.admin_site import GROUP_ADMIN, Site, post_form, site_uow
from tests.support.domain import (
    ADA,
    FRIDAY_0900,
    TEST_TOKEN_KEY,
    book_confirmed,
    book_pending,
)

PAGE = "/admin/groups/demo/agenda/new-bookings"
HALF_HOUR = timedelta(minutes=30)


def _contact(number: int, domain: str) -> ContactInput:
    return replace(ADA, email=f"wave{number}@{domain}")


async def _wave(site: Site, *, bots: int = 3) -> tuple[list[int], int]:
    """Book ``bots`` never confirmed bookings on one domain and a confirmed one an hour later."""
    service = BookingService(site_uow(site), site.clock, TEST_TOKEN_KEY, treatment_buffer=0)
    ids = [
        (
            await book_pending(service, _start(n), slug="demo", contact=_contact(n, "bots.example"))
        ).booking.id
        or 0
        for n in range(bots)
    ]
    site.clock.advance(timedelta(hours=1))
    real = await book_confirmed(
        service,
        group_slug="demo",
        start=_start(bots),
        contact=_contact(99, "own.example"),
        locale="nl",
    )
    site.clock.advance(timedelta(minutes=1))
    return ids, real.booking.id or 0


def _start(number: int) -> datetime:
    """Return a start with a free place: two places in each slot of the open hours."""
    return FRIDAY_0900 + HALF_HOUR * (number // 2)


async def _status(site: Site, booking_id: int) -> tuple[BookingStatus, ChangeReason | None]:
    async with site_uow(site).read() as tx:
        booking = await tx.get_booking(booking_id)
    assert booking is not None
    return booking.status, booking.change_reason


def _listed(text: str) -> list[int]:
    return [int(n) for n in re.findall(r'type="checkbox" id="booking-(\d+)"', text)]


def _ticked(text: str) -> list[int]:
    return [int(n) for n in re.findall(r'name="booking-(\d+)" value="\w+" checked', text)]


async def test_the_page_lists_the_new_bookings_and_what_they_share(site: Site) -> None:
    bots, real = await _wave(site)
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(PAGE)).text

    assert _listed(text) == [real, *reversed(bots)]
    assert _ticked(text) == []
    assert "Nooit bevestigd via de e-mail" in text
    assert "Zelfde maildomein: bots.example" in text
    assert "own.example" not in text  # the domain of one participant is theirs
    assert "wave" not in text  # never the part before the @


async def test_a_share_shows_only_its_bookings_ticked_when_asked(site: Site) -> None:
    bots, _real = await _wave(site)
    await site.login_as(GROUP_ADMIN)
    text = (await site.client.get(PAGE)).text
    links = re.findall(r'href="([^"]*share=domain[^"]*)"', text)
    shown, ticked = (link.replace("&amp;", "&") for link in links)

    only = (await site.client.get(shown)).text
    marked = (await site.client.get(ticked)).text

    assert "bots.example" not in shown + ticked  # part of an address, so not in a URL
    assert _listed(only) == _listed(marked) == _ticked(marked) == [*reversed(bots)]
    assert _ticked(only) == []


@pytest.mark.parametrize(
    "query", ["share=domain&like=99999", "share=secret&like=1", "share=domain&like=x", "days=5"]
)
async def test_an_unknown_choice_shows_all_and_ticks_nothing(site: Site, query: str) -> None:
    bots, real = await _wave(site)
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"{PAGE}?{query}&tick=all")).text

    assert set(_listed(text)) == {*bots, real}
    assert _ticked(text) == []


async def test_nothing_is_cancelled_before_the_second_page(site: Site) -> None:
    bots, real = await _wave(site)
    await site.login_as(GROUP_ADMIN)

    chosen = {f"booking-{bots[0]}": "unconfirmed", f"booking-{real}": "yes"}
    review = await post_form(site, f"{PAGE}/review", {"days": "1", **chosen})

    assert review.status_code == 200
    assert "Afspraken annuleren: 2" in review.text
    assert "Bevestigd: 1." in review.text
    assert f'name="ids" value="{real},{bots[0]}"' in review.text
    assert f'name="unconfirmed" value="{bots[0]}"' in review.text
    assert '<option value="unforeseen" selected' in review.text
    assert (await _status(site, bots[0]))[0] is BookingStatus.PENDING_CONFIRMATION


async def test_a_booking_confirmed_while_the_planner_ticks_is_left_out(site: Site) -> None:
    """The list showed it as never confirmed; the second page says that it is left out."""
    bots, real = await _wave(site)
    await site.login_as(GROUP_ADMIN)
    listed = (await site.client.get(PAGE)).text
    assert f'name="booking-{bots[0]}" value="unconfirmed"' in listed
    assert f'name="booking-{real}" value="yes"' in listed

    chosen = {f"booking-{n}": "unconfirmed" for n in (bots[0], real)}
    review = await post_form(site, f"{PAGE}/review", {"days": "1", **chosen})

    assert f'name="ids" value="{bots[0]}"' in review.text
    assert "Weggelaten: 1." in review.text

    alone = await post_form(site, f"{PAGE}/review", {f"booking-{real}": "unconfirmed"})
    assert alone.status_code == 422
    assert '<a href="#bookings">Weggelaten: 1.' in alone.text


async def test_the_chosen_bookings_are_cancelled_together(site: Site) -> None:
    bots, real = await _wave(site)
    await site.login_as(GROUP_ADMIN)
    ids = ",".join(map(str, bots))

    form = {"ids": ids, "unconfirmed": ids, "days": "3", "reason": "unforeseen"}
    done = await post_form(site, f"{PAGE}/cancel", form)
    again = await post_form(site, f"{PAGE}/cancel", form)

    assert done.status_code == 303
    assert done.headers["location"] == f"{PAGE}?days=3&done=cancelled&count=3"
    assert again.headers["location"] == f"{PAGE}?days=3&done=cancelled_some&count=0"
    for bot in bots:
        assert await _status(site, bot) == (BookingStatus.CANCELLED, ChangeReason.UNFORESEEN)
    assert (await _status(site, real))[0] is BookingStatus.CONFIRMED
    page = (await site.client.get(again.headers["location"])).text
    assert "Geannuleerde afspraken: 0." in page


async def test_choosing_nothing_shows_the_list_with_the_reason(site: Site) -> None:
    bots, _real = await _wave(site)
    await site.login_as(GROUP_ADMIN)

    response = await post_form(site, f"{PAGE}/review", {"days": "1"})

    assert response.status_code == 422
    assert '<a href="#bookings">Vink minstens één afspraak aan' in response.text
    assert set(bots) <= set(_listed(response.text))


async def test_a_missing_reason_shows_the_second_page_again(site: Site) -> None:
    bots, _real = await _wave(site)
    await site.login_as(GROUP_ADMIN)

    response = await post_form(
        site, f"{PAGE}/cancel", {"ids": str(bots[0]), "unconfirmed": str(bots[0]), "days": "1"}
    )

    assert response.status_code == 422
    assert "Afspraken annuleren: 1" in response.text
    assert (await _status(site, bots[0]))[0] is BookingStatus.PENDING_CONFIRMATION


@pytest.mark.parametrize(
    ("path", "form"),
    [
        ("review", {"booking-x": "yes"}),
        ("review", {"booking-²": "yes"}),
        ("cancel", {"ids": "1", "unconfirmed": "x", "reason": "unforeseen"}),
        ("review", {f"booking-{n}": "yes" for n in range(101)}),
        ("cancel", {"ids": "1,x", "reason": "unforeseen"}),
        ("cancel", {"ids": ",".join(map(str, range(101))), "reason": "unforeseen"}),
    ],
)
async def test_malformed_or_too_many_ids_are_rejected(
    site: Site, path: str, form: dict[str, str]
) -> None:
    await site.login_as(GROUP_ADMIN)

    assert (await post_form(site, f"{PAGE}/{path}", form)).status_code == 400


async def test_the_older_bookings_are_on_the_next_page(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    bots, real = await _wave(site)
    monkeypatch.setattr(new_booking_routes, "MAX_BULK", 3)
    await site.login_as(GROUP_ADMIN)

    first = (await site.client.get(PAGE)).text
    second = (await site.client.get(f"{PAGE}?page=2")).text
    beyond = (await site.client.get(f"{PAGE}?page=99")).text

    assert _listed(first) == [real, bots[2], bots[1]]
    assert f'href="{PAGE}?days=1&amp;page=2">Oudere afspraken' in first
    assert "Nieuwere afspraken" not in first
    assert _listed(second) == _listed(beyond) == [bots[0]]
    assert f'href="{PAGE}?days=1">Nieuwere afspraken' in second
    assert "Oudere afspraken" not in second


@pytest.mark.parametrize("step", ["review", "cancel"])
async def test_opening_the_second_page_by_its_address_leads_to_the_list(
    site: Site, step: str
) -> None:
    """A new login and the language links do that; nothing is cancelled."""
    await site.login_as(GROUP_ADMIN)

    plain = await site.client.get(f"{PAGE}/{step}", follow_redirects=False)
    english = await site.client.get(f"{PAGE}/{step}?lang=en&x=1", follow_redirects=False)

    assert (plain.status_code, plain.headers["location"]) == (303, PAGE)
    assert english.headers["location"] == f"{PAGE}?lang=en"


async def test_the_agenda_links_to_the_new_bookings(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)

    assert f'href="{PAGE}"' in (await site.client.get("/admin/groups/demo/agenda")).text
