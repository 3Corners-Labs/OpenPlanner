"""The participant's contact details for staff: on request, and every request audited.

The booking page of the agenda (``/admin/groups/{slug}/bookings/{id}``) is the one admin page
that may show a participant's personal data (ADR 0063 §4). It shows the name, email address
and phone number (ADR 0044 §2) only when a person with ``bookings.view`` on the group asks
for them (*Show contact details*), never by default: a page opened to trace a failed meeting,
or a screenshot of it for support, carries none. The product owner chose this on 2026-11-08,
so that a planner can call a participant whose booking is too late to change while each look
stays accountable. Every request is an audit event under ``bookings.view`` with the detail
``booking.contact_viewed``, the actor, the group and the booking id, never the data itself.
After the purge there is nothing to show, so nothing is audited. What counts as a request is
the web edge's call: only the button on the booking page itself
(``app.web.protection.from_this_page``), never a shared or bookmarked address or a link on
another page. It is a protection, so there is no setting to switch it off (ADR 0042).

When one person makes more than ``contact_reveals_alert_per_hour`` requests (class C) within an
hour, a system event warns once (abuse case: a stolen session or an insider walking many booking
ids; ``app.domain.activity_alert``). Every request counts, also one for the same booking again,
as in the audit log; a refused request does not. It never refuses a request: the product owner
chose an alert on 2026-11-08, so that a planner calling many participants on a bad day is not
stopped.

Above ``contact_reveals_login_limit`` requests within ``contact_reveals_login_hours`` the
platform acts by itself (ADR 0158): every session of the person ends, a signal goes out, and the
contact details show again only after a new login that the provider reports as made after the
question. That login starts a new count for its own session. Another session of the person, stolen
or not, is only asked for that login and ends nothing, so it cannot throw the planner out.

    reveal  bookings.view  group level  the contact details of one booking of the group
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.activity_alert import REVEALS_ALERT
from app.domain.admin import AdminService, require
from app.domain.admin_sessions import EndReason
from app.domain.audit import AuditEvent, Outcome, Source
from app.domain.authorization import Permission, Principal, Target
from app.domain.booking import Contact
from app.domain.lookups import group_booking
from app.domain.ports import Clock, Transaction, UnitOfWork

CONTACT_VIEWED = "booking.contact_viewed"
"""The audit detail of a request for a participant's contact details."""


PROOF_EVENT = "booking.contact_proof_required"
"""System event of a person, its actor, whose sessions ended at the limit (ADR 0158)."""

PROOF_REASON = "contact_limit_reached"
"""Reason of ``PROOF_EVENT``."""


@dataclass(frozen=True)
class ContactLimit:
    """How many requests one real login allows (class C, ADR 0158).

    Attributes:
        requests: Requests by one person (``contact_reveals_login_limit``).
        period: The period they count over (``contact_reveals_login_hours``).
    """

    requests: int
    period: timedelta


class LoginProofRequired(Exception):  # noqa: N818 - control flow, the edge starts a login
    """The person is over the limit and must really log in before contact details show."""


class ParticipantContactService:
    """Application service that shows a participant's contact details to staff, audited.

    Args:
        uow: Opens database transactions.
        clock: Current time, for the audit event.
        admin: Authorises every request, audits refusals, and records each request with its
            hourly alert (``contact_reveals_alert_per_hour``).
        limit: Returns how many requests one real login allows.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        limit: Callable[[], ContactLimit],
    ) -> None:
        """Store the collaborators."""
        self._limit = limit
        self._uow = uow
        self._clock = clock
        self._admin = admin

    async def reveal(
        self, principal: Principal, slug: str, booking_id: int, proven_at: datetime | None
    ) -> Contact | None:
        """Return the contact details of one booking of the group, and audit the request.

        The audit event is written in the same transaction that reads the booking, so the
        details are only returned once the request is on record; so is the warning when this
        request takes the person above the hourly threshold.

        Args:
            principal: Who asks.
            slug: The group.
            booking_id: The booking.
            proven_at: When this session's person last really logged in on request; requests
                before it no longer count against the limit.

        Returns:
            The participant's contact, or ``None`` when their personal data have been deleted
            (nothing is audited then).

        Raises:
            DomainError: ``not_permitted``, ``group_not_found`` (from the authorisation) or
                ``booking_not_found`` (also for a booking of another group, the same answer as
                for an unknown id).
            LoginProofRequired: Over the limit; the first time in the period, and when a real
                login is used up, every session of the person has ended.
        """
        target = require(
            await self._admin.authorize(principal, Permission.BOOKINGS_VIEW, group_slug=slug)
        ).target
        async with self._uow.locked() as tx:
            booking, _ = await group_booking(tx, slug, booking_id)
            if booking.contact is None:
                return None
            now = self._clock.now()
            window = now - self._limit().period
            proven = proven_at if proven_at is not None and proven_at > window else None
            over = await self._over_limit(tx, principal, proven or window)
            if over:
                stopped = await tx.count_audit_events(PROOF_EVENT, window, actor=principal.subject)
                if proven or not stopped:
                    await _end_sessions(tx, principal, target, now)
            else:
                await self._admin.record_change(
                    tx,
                    now,
                    principal,
                    Permission.BOOKINGS_VIEW,
                    target.organisation,
                    target.group,
                    CONTACT_VIEWED,
                    booking_id=booking_id,
                )
        if over:  # raised once the ended sessions and the event are stored
            raise LoginProofRequired
        return booking.contact

    async def _over_limit(self, tx: Transaction, principal: Principal, since: datetime) -> bool:
        """Whether the person used up the requests that one real login allows."""
        return await REVEALS_ALERT.count(tx, principal.subject, since) >= self._limit().requests


async def _end_sessions(
    tx: Transaction, principal: Principal, target: Target, now: datetime
) -> None:
    """End every session of the person and put it on record as a signal."""
    ended = await tx.end_admin_sessions_of(principal.subject, EndReason.REJECTED, now)
    await tx.add_audit_event(
        AuditEvent(
            now,
            principal.subject,
            PROOF_EVENT,
            Outcome.FAILURE,
            PROOF_REASON,
            target.organisation,
            target.group,
            f"sessions:{ended}",
            Source.SYSTEM,
        )
    )
