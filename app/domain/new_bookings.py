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
fewer than ``LEAST_SHARED`` different addresses have is never shown; a share is named in a link by
one of its bookings, never by the domain, so no part of an address gets into a URL or a log.
"""

from collections import defaultdict
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.booking import Booking, stored_id
from app.domain.login_domains import domain_of

LEAST_SHARED = 3
"""Bookings that must share something before it is shown, and different email addresses before a
mail domain is. Fixed: it keeps the mail domain of one or two participants off the page."""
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

    @property
    def minutes_from(self) -> datetime:
        """The start of the ten minutes it was made in."""
        past = self.made_at.timestamp() % SAME_MINUTES.total_seconds()
        return self.made_at - timedelta(seconds=past)

    @property
    def mail_domain(self) -> str:
        """The part after the @ of its email address; empty once the details are deleted.

        Part of an email address, so never in a URL, log or event.
        """
        contact = self.booking.contact
        return domain_of(contact.email) if contact else ""

    def trait(self, kind: ShareKind) -> Hashable:
        """Return what groups the booking with others of ``kind``; ``None`` when nothing does."""
        match kind:
            case ShareKind.UNCONFIRMED:
                return True if self.booking.unverified else None
            case ShareKind.MINUTES:
                return self.minutes_from
            case ShareKind.DOMAIN:
                return self.mail_domain or None


@dataclass(frozen=True)
class Share:
    """Something several new bookings have in common.

    Attributes:
        kind: What they share.
        members: The bookings that share it; the first names the share in a link.
    """

    kind: ShareKind
    members: tuple[NewBooking, ...]

    @property
    def example(self) -> NewBooking:
        """The booking that stands for the share."""
        return self.members[0]


def _may_show(kind: ShareKind, members: Sequence[NewBooking]) -> bool:
    """Return whether enough bookings share it; a mail domain needs as many different addresses.

    One participant may hold several bookings, and their own domain can be their surname.
    ``name+1@`` and ``name+2@`` are one mailbox at most providers, so they count as one.
    """
    if kind is ShareKind.DOMAIN:
        contacts = (new.booking.contact for new in members)
        names = {c.email.rpartition("@")[0].partition("+")[0].lower() for c in contacts if c}
        return len(names) >= LEAST_SHARED
    return len(members) >= LEAST_SHARED


def shares_of(bookings: Sequence[NewBooking]) -> list[Share]:
    """Return what enough of ``bookings`` share, per kind the largest first."""
    shares: list[Share] = []
    for kind in ShareKind:
        same: defaultdict[Hashable, list[NewBooking]] = defaultdict(list)
        for new in bookings:
            if (trait := new.trait(kind)) is not None:
                same[trait].append(new)
        shown = [members for members in same.values() if _may_show(kind, members)]
        shown.sort(key=len, reverse=True)
        shares += [Share(kind, tuple(members)) for members in shown[:MOST_SHARES]]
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
    return members if _may_show(kind, members) else []
