"""The last message to whoever may stop getting the alerts (ADR 0162).

Somebody who removes a target, or changes the bot or the mail server the alerts travel by, could
otherwise make the message about it travel by the new route, or not at all::

    hold(targets) ─► the senders as they are now ─► the change is stored ─► tell(held)

A recipient that confirmed did so by the old route, so its confirmation ends here as well, and
the link of an open question with it (``app.domain.alert_recipients``).

So the route is taken before the change and used after it: nobody is told of a change that was
refused, and the message never depends on what the change made of the route.
"""

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from app.domain.alert_model import AlertTarget, RenderedAlert
from app.domain.alerts import Alert, AlertLevel, mail_targets
from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Outcome, Source
from app.domain.ports import (
    AlertSender,
    AlertSenders,
    Clock,
    IntegrationError,
    UnitOfWork,
)

DELIVERY_FAILED = "alert.delivery_failed"
"""System event of a failed delivery; deliberately not an alert rule (no loop)."""

DEFAULT_LOCALE = "nl"
"""The locale of the platform's alerts (CLAUDE.md: Dutch by default)."""

PATIENCE = 15.0
"""Seconds a last message may take: the change is stored, and the admin waits for the page."""

LAST_ALERT = "alert.last"
"""``Alert.action`` of the last message to a target that may stop getting the alerts."""


def delivery_failure(target: AlertTarget, alert: Alert, error: str, now: datetime) -> AuditEvent:
    """Return the system event of a failed delivery (codes only; never an alert itself)."""
    return AuditEvent(
        now,
        SYSTEM_ACTOR,
        DELIVERY_FAILED,
        Outcome.FAILURE,
        error[:64],
        alert.organisation,
        alert.group,
        f"target:{target.id or 0},kind:{target.kind.value},alert:{alert.action}",
        Source.SYSTEM,
    )


@dataclass(frozen=True)
class Held:
    """A target with the sender that reaches it now, or why there is none."""

    target: AlertTarget
    sender: AlertSender | None
    error: str = "no_sender"


class Farewell:
    """Tells alert targets that their alerts may stop.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        senders: The sender of a target (``AlertSenders``).
        compose: Writes an alert out, the same composer as the notifier's.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        senders: AlertSenders,
        compose: Callable[[Alert, AlertTarget, int, str], RenderedAlert],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._senders = senders
        self._compose = compose

    async def hold(self, targets: Sequence[AlertTarget]) -> list[Held]:
        """Return ``targets`` with the route each has now; call it before the change."""
        held = []
        for target in targets:
            try:
                held.append(Held(target, await self._senders.sender(target)))
            except IntegrationError as error:
                held.append(Held(target, None, error.code))
        return held

    async def hold_mail(self, organisation_id: int | None) -> list[Held]:
        """Return who gets alerts through this mail server, by the route it is now."""
        async with self._uow.read() as tx:
            targets = await mail_targets(tx, organisation_id)
        return await self.hold(targets)

    async def tell(self, held: Sequence[Held], organisation: str | None, reason: str) -> None:
        """Send the last message by the held routes, all at once; call it after the change.

        A message that fails is recorded and changes nothing else.
        """
        if not held:
            return
        now = self._clock.now()
        async with self._uow.read() as tx:
            owner = await tx.get_organisation(organisation) if organisation else None
        locale = owner.default_locale if owner else DEFAULT_LOCALE
        alert = Alert(LAST_ALERT, AlertLevel.WARNING, reason, organisation, None, "", now, now)
        async with self._uow.locked() as tx:
            for one in held:
                # The confirmation came by the old route; nothing happens for a target that is gone.
                # Before the sending, which takes time: a question asked meanwhile stays.
                await tx.save_alert_question(
                    replace(one.target, confirmed_at=None, asked_at=None, question_hash=None)
                )
        errors = await asyncio.gather(*(self._send(one, alert, locale) for one in held))
        async with self._uow.locked() as tx:
            for one, error in zip(held, errors, strict=True):
                if error is not None:
                    await tx.add_audit_event(delivery_failure(one.target, alert, error, now))

    async def _send(self, held: Held, alert: Alert, locale: str) -> str | None:
        """Send to one target; return ``None`` on success, else the error code."""
        if held.sender is None:
            return held.error
        try:
            async with asyncio.timeout(PATIENCE):
                await held.sender.send(
                    held.target.address, self._compose(alert, held.target, 0, locale)
                )
        except IntegrationError as error:
            return error.code
        except TimeoutError:
            return "timeout"
        return None
