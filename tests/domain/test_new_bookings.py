"""What the new bookings of a service share (ADR 0160 step 2)."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from app.domain.booking import Booking, BookingStatus, Contact
from app.domain.new_bookings import (
    LEAST_SHARED,
    MOST_SHARES,
    NewBooking,
    ShareKind,
    narrowed,
    shares_of,
)
from app.domain.scheduling import PhoneMode

MADE = datetime(2026, 1, 2, 8, 3, tzinfo=UTC)


def _new(
    number: int,
    *,
    domain: str = "",
    made: datetime | None = None,
    unconfirmed: bool = False,
) -> NewBooking:
    """Return new booking ``number``; without arguments it shares nothing with another."""
    contact = Contact.create(
        first_name="Ada",
        last_name="Voorbeeld",
        email=f"p{number}@{domain or f'own{number}.example'}",
        phone=None,
        phone_mode=PhoneMode.HIDDEN,
    )
    made_at = made or MADE + timedelta(hours=number)
    booking = Booking(
        id=number,
        group_id=1,
        slot_id=1,
        start=MADE + timedelta(days=9),
        end=MADE + timedelta(days=9, minutes=30),
        status=BookingStatus.PENDING_CONFIRMATION if unconfirmed else BookingStatus.CONFIRMED,
        contact=contact,
        locale="nl",
        token_hash="x",  # noqa: S106 - no secret
        created_at=made_at,
        confirm_by=MADE + timedelta(days=1),
        confirmed_at=None if unconfirmed else made_at,
    )
    return NewBooking(booking, made_at)


def test_bookings_that_have_nothing_in_common_share_nothing() -> None:
    assert shares_of([_new(n) for n in range(1, 9)]) == []


def test_a_mail_domain_shows_from_three_bookings_on() -> None:
    two = [_new(n, domain="bots.example") for n in range(1, LEAST_SHARED)]
    three = [*two, _new(LEAST_SHARED, domain="BOTS.example")]

    assert shares_of(two) == []
    (share,) = shares_of(three)
    assert (share.kind, share.example.mail_domain) == (ShareKind.DOMAIN, "bots.example")
    assert len(share.members) == 3


def test_a_link_to_a_domain_of_two_bookings_reveals_nothing() -> None:
    two = [_new(n, domain="own.example") for n in (1, 2)]

    assert narrowed(two, ShareKind.DOMAIN, 1) == []


def test_the_domain_of_one_participant_with_three_bookings_stays_hidden() -> None:
    first = _new(1, domain="own.example")
    same = [NewBooking(replace(first.booking, id=n), MADE + timedelta(hours=n)) for n in (1, 2, 3)]

    assert shares_of(same) == []
    assert narrowed(same, ShareKind.DOMAIN, 1) == []


def test_variants_of_one_address_do_not_show_its_domain() -> None:
    contact = _new(1, domain="own.example").booking.contact
    assert contact is not None
    variants = [
        NewBooking(
            replace(new.booking, contact=replace(contact, email=f"me+{n}@own.example")), MADE
        )
        for n in (1, 2, 3)
        for new in [_new(n)]
    ]

    assert ShareKind.DOMAIN not in {share.kind for share in shares_of(variants)}


def test_bookings_made_in_the_same_ten_minutes_share_them() -> None:
    inside = [_new(n, made=datetime(2026, 1, 2, 8, m, tzinfo=UTC)) for n, m in ((1, 0), (2, 5))]
    last = _new(3, made=datetime(2026, 1, 2, 8, 9, 59, tzinfo=UTC))
    after = _new(4, made=datetime(2026, 1, 2, 8, 10, tzinfo=UTC))

    (share,) = shares_of([*inside, last, after])

    assert (share.kind, len(share.members)) == (ShareKind.MINUTES, 3)
    assert share.example.minutes_from == datetime(2026, 1, 2, 8, 0, tzinfo=UTC)
    assert [n.id for n in narrowed([*inside, last, after], ShareKind.MINUTES, 2)] == [1, 2, 3]


def test_never_confirmed_leaves_out_the_confirmed_ones() -> None:
    bookings = [_new(n, unconfirmed=n != 2) for n in range(1, 5)]

    (share,) = shares_of(bookings)

    assert (share.kind, len(share.members)) == (ShareKind.UNCONFIRMED, 3)
    assert [n.id for n in narrowed(bookings, ShareKind.UNCONFIRMED, 1)] == [1, 3, 4]
    assert narrowed(bookings, ShareKind.UNCONFIRMED, 2) == []  # confirmed itself


def test_a_service_without_confirmation_has_no_unconfirmed_bookings() -> None:
    plain = [_new(n) for n in range(1, 5)]
    bookings = [
        NewBooking(replace(n.booking, confirm_by=None, confirmed_at=None), n.made_at) for n in plain
    ]

    assert shares_of(bookings) == []


def test_the_largest_shares_come_first_and_the_list_is_short() -> None:
    sizes = {f"d{size}.example": size for size in range(3, 3 + MOST_SHARES + 2)}
    bookings = []
    for domain, size in sizes.items():
        bookings += [_new(len(bookings) + i, domain=domain) for i in range(1, size + 1)]

    shares = shares_of(bookings)

    assert [len(s.members) for s in shares] == [9, 8, 7, 6, 5]


def test_an_unknown_example_or_purged_details_share_nothing() -> None:
    bookings = [_new(n, domain="bots.example") for n in range(1, 4)]
    purged = NewBooking(replace(bookings[0].booking, contact=None), bookings[0].made_at)

    assert narrowed(bookings, ShareKind.DOMAIN, 99) == []
    assert narrowed([purged, *bookings[1:]], ShareKind.DOMAIN, 1) == []


def test_the_representation_names_no_email_address() -> None:
    assert "bots" not in repr(_new(1, domain="bots.example"))
