"""Review the bookings of a wave: what they share, and which of them to look at (ADR 0160 step 2).

After the alert ``booking.wave`` a planner has to find the false bookings among the real ones.
One booking tells little; many that share something tell more:

    never confirmed   the participant did not use the link in the email
    same minutes      made in the same ten minutes
    same mail domain  the part after the @, only when several bookings share it

    new bookings ─► shares_of ─► the planner opens one share ─► narrowed ─► ticks and confirms
        ─► ``PlannerService.cancel_many``

Nothing here says that a booking is false, and nothing is cancelled by itself: real participants
share a mail provider or a minute too. A mail domain is part of an email address, so one that
fewer than ``LEAST_SHARED`` bookings have is never shown; a share is named in a link by one of its
bookings, never by the domain, so no part of an address gets into a URL or a log.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.booking import Booking, stored_id

LEAST_SHARED = 3
"""Bookings that must share something before it is shown. Fixed: it keeps the mail domain of one
or two participants off the page."""
MOST_SHARES = 5
"""Shares of one kind the page lists, the largest first: a presentation limit."""
SAME_MINUTES = timedelta(minutes=10)
"""The length of *the same minutes*. Fixed, part of what the share means."""


class ShareKind(StrEnum):
    """What several bookings can have in common."""

    UNCONFIRMED = "unconfirmed"
    MINUTES = "minutes"
    DOMAIN = "domain"


@dataclass(frozen=True)
class NewBooking:
    """A booking and the moment the participant made it.

    Attributes:
        booking: The booking as it is now.
        made_at: When it was made; for a booking that was moved since, when the first was made.
    """

    booking: Booking
    made_at: datetime

    @property
    def id(self) -> int:
        """The id of the booking."""
        return stored_id(self.booking)

    def trait(self, kind: ShareKind) -> str | datetime | None:
        """Return what the booking has of ``kind``, or ``None`` when it has nothing to share."""
        match kind:
            case ShareKind.UNCONFIRMED:
                return kind.value if self.booking.unverified else None
            case ShareKind.MINUTES:
                past = self.made_at.timestamp() % SAME_MINUTES.total_seconds()
                return self.made_at - timedelta(seconds=past)
            case ShareKind.DOMAIN:
                contact = self.booking.contact
                return contact.email.rpartition("@")[2].lower() if contact else None


@dataclass(frozen=True)
class Share:
    """Something several new bookings have in common.

    Attributes:
        kind: What they share.
        count: How many bookings share it.
        example: The id of one of them, which names the share in a link.
        since: Start of the ten minutes, for ``minutes``.
        domain: The mail domain, for ``domain``; part of an email address, so never in a URL,
            log or event.
    """

    kind: ShareKind
    count: int
    example: int
    since: datetime | None = None
    domain: str | None = None


def shares_of(bookings: Sequence[NewBooking]) -> list[Share]:
    """Return what at least ``LEAST_SHARED`` of ``bookings`` share, per kind the largest first."""
    shares: list[Share] = []
    for kind in ShareKind:
        same: defaultdict[str | datetime, list[NewBooking]] = defaultdict(list)
        for new in bookings:
            if (trait := new.trait(kind)) is not None:
                same[trait].append(new)
        largest = sorted(same.items(), key=lambda item: len(item[1]), reverse=True)
        shares += [
            Share(
                kind,
                len(members),
                members[0].id,
                since=trait if isinstance(trait, datetime) else None,
                domain=trait if kind is ShareKind.DOMAIN and isinstance(trait, str) else None,
            )
            for trait, members in largest[:MOST_SHARES]
            if len(members) >= LEAST_SHARED
        ]
    return shares


def narrowed(bookings: Sequence[NewBooking], kind: ShareKind, example: int) -> list[NewBooking]:
    """Return the bookings that share ``kind`` with the booking ``example``, in their order.

    Empty when ``example`` is not among them (any more) or too few share it to be shown, so a
    made-up link tells nobody that two bookings have the same mail domain.
    """
    trait = next((new.trait(kind) for new in bookings if new.id == example), None)
    if trait is None:
        return []
    members = [new for new in bookings if new.trait(kind) == trait]
    return members if len(members) >= LEAST_SHARED else []
