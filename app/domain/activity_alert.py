"""A warning when one person does an audited thing unusually often within an hour.

A compromised account, a stolen session or an insider shows up as volume: one planner changing
many bookings (ADR 0044), one person asking for many participants' contact details (ADR 0044
§2). Each alert counts one person's successful audit events under one permission over the past
hour. The event that takes the count one above the threshold (a class C setting) writes one
system event, so a burst raises one warning, not one per action. It only warns, never refuses:
the action goes ahead, because a false alarm must not stop staff from helping a participant.

    AdminService.record_change(.., permission, ..)               (app.domain.admin)
        ─► event stored ─► alert_for(permission).check(tx, event, n = its threshold)
        ─► count(event.actor, permission, success, past hour) == n + 1
        ─► system event <alert>, failure, <reason>, "actor:<subject>,<counted>:<count>"

The rule that keeps this exact: every counted event is written through
``AdminService.record_change``, which runs the check in the same transaction with the threshold
the composition root gave the service (``app/main.py``: the class C settings). The module's
``record_change`` and ``AdminService.record`` refuse a counted success, the service refuses a
counted permission it has no threshold for, and ``tests/conftest.py`` fails the test run on a
counted success built anywhere else on the paths the tests reach. A
counted event written without the check could carry the count past threshold + 1 unseen, and
that burst would raise nothing. A refused attempt is not a success, so it never counts.

The warning carries the actor's subject identifier and a count, never a participant's data. It
sits at the organisation and group of the event that crossed the threshold, so whoever may read
that group's audit log sees it, and it is shipped with the other system events (ADR 0034). The
count covers every scope the person works in. The warning on contact details is also a signal of
``app.domain.alerts`` (ADR 0156), so it reaches a person; the one on changes stays in the log.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Outcome, Source
from app.domain.authorization import Permission
from app.domain.ports import Transaction

WINDOW = timedelta(hours=1)
"""The period an alert counts over (fixed: each threshold is a number per hour)."""


@dataclass(frozen=True)
class ActivityAlert:
    """One kind of warning about many audited actions by one person within an hour.

    Attributes:
        permission: The permission whose successful events it counts (``bookings.manage``).
        action: System event key of the warning (``planner.changes_alert``).
        reason: Reason code of the warning (``too_many_changes``).
        counted: Key that carries the count in the warning's detail (``changes``).
    """

    permission: Permission
    action: str
    reason: str
    counted: str

    async def count(self, tx: Transaction, actor: str, since: datetime) -> int:
        """Return how many of these events ``actor`` caused since then."""
        return await tx.count_audit_events(
            self.permission.value, since, actor=actor, outcome=Outcome.SUCCESS
        )

    async def check(self, tx: Transaction, event: AuditEvent, threshold: int) -> None:
        """Warn when ``event``, just recorded, takes its actor one above ``threshold``.

        Counts the actor's successful events under ``permission`` since an hour before
        ``event.at``, ``event`` included.
        """
        since = event.at - WINDOW
        count = await self.count(tx, event.actor, since)
        if count != threshold + 1:
            return
        await tx.add_audit_event(
            AuditEvent(
                event.at,
                SYSTEM_ACTOR,
                self.action,
                Outcome.FAILURE,
                self.reason,
                event.organisation,
                event.group,
                f"actor:{event.actor},{self.counted}:{count}",
                Source.SYSTEM,
            )
        )


CHANGES_ALERT = ActivityAlert(
    Permission.BOOKINGS_MANAGE, "planner.changes_alert", "too_many_changes", "changes"
)
"""Above ``planner_changes_alert_per_hour`` changes under ``bookings.manage`` (ADR 0044): a
planner's change, a retried call, a fallback ended by hand."""

REVEALS_ALERT = ActivityAlert(
    Permission.BOOKINGS_VIEW, "booking.contact_reveals_alert", "too_many_contact_reveals", "reveals"
)
"""Above ``contact_reveals_alert_per_hour`` requests for contact details (ADR 0044 §2), the only
audited success under ``bookings.view``."""

ALERTS: tuple[ActivityAlert, ...] = (CHANGES_ALERT, REVEALS_ALERT)
"""Every activity alert; at most one per permission."""

COUNTED_ACTIONS = frozenset(alert.permission.value for alert in ALERTS)
"""The audit actions whose successes an alert counts: only ``AdminService.record_change``
writes them."""

_BY_PERMISSION = {alert.permission: alert for alert in ALERTS}


def alert_for(permission: Permission) -> ActivityAlert | None:
    """Return the alert that counts ``permission``'s successful events, if any."""
    return _BY_PERMISSION.get(permission)
