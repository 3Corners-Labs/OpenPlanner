"""The signal that somebody weakened the means by which others would notice (ADR 0162).

Whoever wants to act unseen first takes away the witnesses: a log destination, an address that
gets the alerts, the bot or the mail server they travel by. Each such change stays allowed,
because staff change and platforms move, but it is never silent:

    change ─► audit event (who, what)           as every change
           ─► ``protection.weakened``           in the same transaction, a signal (ADR 0156)
                ─► the alert targets that are left (``app.domain.alert_delivery``)
           ─► who may stop getting them         one last message (``app.domain.alert_farewell``)

The event names codes and ids only, never an address or a credential.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

from app.domain.audit import AuditEvent, Outcome, Source
from app.domain.log_destinations import level_rank

PROTECTION_WEAKENED = "protection.weakened"
"""System event of a change that takes away a witness; its actor is who made the change."""

LOG_DESTINATION = "log_destination_weakened"
"""Reason: a running log destination was switched off, deleted, narrowed or pointed elsewhere."""

ALERT_TARGET = "alert_target_weakened"
"""Reason: an address or space no longer gets the alerts, or only the outages."""

ALERT_BOT = "alert_bot_changed"
"""Reason: the bot that posts the alerts in Webex spaces was replaced or removed."""

ALERT_MAIL = "alert_mail_changed"
"""Reason: the mail server that alerts travel by was changed or removed."""

APPROVAL = "approval_weakened"
"""Reason: a heavy change needs one person instead of two, a shorter wait or no approval."""

BY_DOCUMENT = "document"
"""Stands for the id where a configuration document made the change: it knows objects by name,
and the audit event of the change, in the same transaction, says which."""

ORGANISATION_DELETED = "organisation.deleted"
"""``what`` of an organisation that is deleted with its alert targets; the platform's targets
hear it, its own have nothing left to be told about."""

_ELSEWHERE = frozenset({"kind", "address", "index", "index_name", "source", "secret", "ca_pem"})
"""Changed fields after which a destination's lines may arrive somewhere else, or nowhere."""


@dataclass(frozen=True)
class Reach:
    """Which lines a log destination gets (``log_destinations.accepts``)."""

    min_level: str
    categories: Collection[str]
    include_diagnostic: bool
    include_trace: bool


def gets_less(changed: Collection[str], before: Reach, after: Reach) -> bool:
    """Whether a destination's platform gets fewer lines after the change, or none.

    Args:
        changed: The names of the changed fields.
        before: Which lines it gets now.
        after: Which lines it gets after the change.
    """
    return bool(
        _ELSEWHERE.intersection(changed)
        or set(before.categories) - set(after.categories)
        or level_rank(after.min_level) > level_rank(before.min_level)
        or (before.include_diagnostic and not after.include_diagnostic)
        or (before.include_trace and not after.include_trace)
    )


def weakened(
    now: datetime,
    actor: str,
    reason: str,
    what: str,
    organisation: str | None = None,
    turn: int = 0,
) -> AuditEvent:
    """Return the signal of one weakened protection.

    ``at`` in the detail (milliseconds) makes every change an alert of its own: a harmless
    change first must not hold back the message about the real one as a repeat of the same.

    Args:
        now: When it was changed.
        actor: Subject of who changed it.
        reason: One of the reasons of this module.
        what: Which one and how, such as ``log_destination.3.disabled``.
        organisation: The organisation's slug, ``None`` for the platform's.
        turn: Tells apart the changes that one document makes at the same moment.
    """
    return AuditEvent(
        now,
        actor,
        PROTECTION_WEAKENED,
        Outcome.FAILURE,
        reason,
        organisation,
        None,
        f"what:{what},at:{int(now.timestamp() * 1000)}-{turn}",
        Source.SYSTEM,
    )
