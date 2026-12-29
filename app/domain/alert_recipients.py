"""Whether a recipient of the alerts gets them, by its own word (ADR 0162 step 2).

An address on a list proves nothing: it can be mistyped, belong to somebody who left, or end in a
mailbox nobody reads. So a recipient is asked, by the route its alerts travel::

    Send a test alert ─► message with a link ─► page with one button ─► confirmed for a period
                                                (opening it confirms nothing: mail scanners do)
    the last tenth of the period ─► asked again; once more when the period is over

A link works once, until a newer question replaces it, and for a tenth of the period. Only the
hash of its token is stored. Nothing is blocked by the answer: who did not confirm keeps getting
the alerts, and the portal shows that fewer than ``NEEDED`` recipients did.

Two confirmed addresses are not proof of two people; software cannot see that.
"""

import secrets
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

from app.domain.alert_farewell import DEFAULT_LOCALE, delivery_failure
from app.domain.alert_model import AlertTarget, RenderedAlert
from app.domain.alerts import Alert, AlertLevel
from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Outcome, Source
from app.domain.held_changes import HeldChange
from app.domain.ports import AlertSenders, Clock, IntegrationError, UnitOfWork
from app.domain.tokens import hash_token
from app.domain.tunable import value_of

NEEDED = 2
"""Confirmed recipients of the platform's alerts an installation should have (ADR 0162 point 4):
fixed, because one is a single person who can leave or be the one the alarm is about."""
QUESTION = "alert.question"
"""``Alert.action`` of the question, for the event of one that could not be sent."""
CONFIRMED = "alert.recipient_confirmed"
"""System event of a recipient that confirmed; it names the target, never its address."""
_TOKEN_BYTES = 32
"""Random bytes in a link's token, written as hex: a Webex space reads ``_`` as markup."""
_PARTS = 10
"""The part of the period in which the question is open: a tenth."""
_RETRY_AFTER = timedelta(days=1)
"""How long the worker waits after a question it could not send."""


class AlertWriter(Protocol):
    """Writes the messages of the alerts out in a language (ADR 0082 point 9, ADR 0162)."""

    def __call__(
        self, alert: Alert, target: AlertTarget, suppressed: int, locale: str
    ) -> RenderedAlert:
        """Return ``alert`` for ``target``; ``suppressed`` reports were counted, not sent."""
        ...

    def question(self, token: str, locale: str) -> RenderedAlert:
        """Return the test message with the link that confirms its recipient."""
        ...

    def held(self, change: HeldChange, token: str, locale: str) -> RenderedAlert:
        """Return the message that a heavy change waits, with the link that stops it."""
        ...


class RecipientState(StrEnum):
    """What is known about a recipient now."""

    UNCONFIRMED = "unconfirmed"
    ASKED = "asked"
    CONFIRMED = "confirmed"
    LAPSED = "lapsed"


def confirmed_until(target: AlertTarget, period: timedelta) -> datetime | None:
    """Return when the confirmation of ``target`` ends, ``None`` while there is none."""
    return target.confirmed_at + period if target.confirmed_at else None


def state_of(target: AlertTarget, now: datetime, period: timedelta) -> RecipientState:
    """Return what is known about ``target``; an open question shows only without a confirmation."""
    until = confirmed_until(target, period)
    if until is not None and now < until:
        return RecipientState.CONFIRMED
    if _open(target, now, period):
        return RecipientState.ASKED
    return RecipientState.UNCONFIRMED if until is None else RecipientState.LAPSED


@dataclass(frozen=True)
class Coverage:
    """How many recipients of the platform's alerts are confirmed, and how many should be."""

    confirmed: int
    needed: int = NEEDED

    @property
    def lacking(self) -> bool:
        """Whether that is too few: the finding of ADR 0162 point 4."""
        return self.confirmed < self.needed


def coverage_of(targets: Iterable[AlertTarget], now: datetime, period: timedelta) -> Coverage:
    """Return how many of ``targets`` are confirmed; one mailbox written twice counts once."""
    confirmed = (t for t in targets if state_of(t, now, period) is RecipientState.CONFIRMED)
    return Coverage(len({t.mailbox for t in confirmed}))


def new_question(target: AlertTarget, now: datetime) -> tuple[AlertTarget, str]:
    """Return ``target`` as asked now, to be stored, and the token its message must hold."""
    token = secrets.token_hex(_TOKEN_BYTES)
    return replace(target, asked_at=now, question_hash=hash_token(token)), token


def question_due(target: AlertTarget, now: datetime, period: timedelta) -> bool:
    """Whether ``target`` is asked again now: once in the last tenth, once when it is over.

    Who never confirmed is not asked by itself; the administrator sends that first question.
    """
    ends = confirmed_until(target, period)
    if ends is None:
        return False
    moment = ends if now >= ends else ends - period / _PARTS
    return now >= moment and (target.asked_at is None or target.asked_at < moment)


def _open(target: AlertTarget, now: datetime, period: timedelta) -> bool:
    """Whether the link of the last question still works."""
    return target.asked_at is not None and now < target.asked_at + period / _PARTS


async def send(senders: AlertSenders, target: AlertTarget, message: RenderedAlert) -> str | None:
    """Send ``message`` to ``target``; return ``None`` on success, else the error code.

    ``no_sender`` when the target's channel is not set up (no email channel, no bot token).
    """
    try:
        sender = await senders.sender(target)
        if sender is None:
            return "no_sender"
        await sender.send(target.address, message)
    except IntegrationError as error:
        return error.code
    return None


class RecipientCheck:
    """Asks recipients whether the alerts arrive, and takes their answer.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        senders: The sender of a target (``AlertSenders``).
        writer: Writes the question out.
        period: How long a confirmation counts (``alert_recipient_confirm_days``).
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        senders: AlertSenders,
        writer: AlertWriter,
        period: timedelta | Callable[[], timedelta],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._senders = senders
        self._writer = writer
        self._period = period
        self._failed: dict[int | None, datetime] = {}

    @property
    def period(self) -> timedelta:
        """How long a confirmation counts now."""
        return value_of(self._period)

    def state(self, target: AlertTarget) -> tuple[RecipientState, datetime | None]:
        """Return what is known about ``target`` now, and until when its confirmation counts."""
        return state_of(target, self._clock.now(), self.period), confirmed_until(
            target, self.period
        )

    def coverage(self, targets: Iterable[AlertTarget]) -> Coverage:
        """Return how many of ``targets`` are confirmed now."""
        return coverage_of(targets, self._clock.now(), self.period)

    async def ask(self, target: AlertTarget, locale: str) -> str | None:
        """Ask ``target`` now, whatever it answered before; return ``None`` or the error code.

        ``removed`` when the target is gone. A confirmation there is stays as it is.
        """
        asked = await self._open_question(target, only_due=False)
        return "removed" if asked is None else await self._send(*asked, locale)

    async def ask_again(
        self,
        targets: Sequence[AlertTarget],
        locales: Mapping[int | None, str],
        slugs: Mapping[int | None, str | None],
    ) -> int:
        """Ask who of ``targets`` is due; return how many questions went out.

        A question that cannot be sent is a system event, and is tried again a day later.

        Args:
            targets: The stored targets.
            locales: The language per organisation id.
            slugs: The organisation slug per organisation id, for the event.
        """
        sent = 0
        now = self._clock.now()
        for target in targets:
            failed = self._failed.get(target.id)
            if failed is not None and now < failed + _RETRY_AFTER:
                continue
            if not question_due(target, now, self.period):
                continue
            asked = await self._open_question(target, only_due=True)
            if asked is None:
                continue  # removed, or another worker asked it
            locale = locales.get(target.organisation_id, DEFAULT_LOCALE)
            error = await self._send(*asked, locale)
            if error is None:
                sent += 1
                continue
            self._failed[target.id] = now
            slug = slugs.get(target.organisation_id)
            alert = Alert(QUESTION, AlertLevel.WARNING, QUESTION, slug, None, "", now, now)
            async with self._uow.locked() as tx:
                await tx.add_audit_event(delivery_failure(target, alert, error, now))
        return sent

    async def is_open(self, token: str) -> bool:
        """Whether the link with ``token`` can still confirm; changes nothing."""
        async with self._uow.read() as tx:
            return self._still_open(await tx.alert_target_by_question(hash_token(token)))

    async def confirm(self, token: str) -> bool:
        """Confirm the recipient that got ``token``; return whether the link still worked."""
        now = self._clock.now()
        async with self._uow.locked() as tx:
            target = await tx.alert_target_by_question(hash_token(token))
            if target is None or not self._still_open(target):
                return False
            await tx.save_alert_question(replace(target, confirmed_at=now, question_hash=None))
            owner = (
                await tx.get_organisation_by_id(target.organisation_id)
                if target.organisation_id is not None
                else None
            )
            await tx.add_audit_event(
                AuditEvent(
                    now,
                    SYSTEM_ACTOR,
                    CONFIRMED,
                    Outcome.SUCCESS,
                    "",
                    owner.slug if owner else None,
                    None,
                    f"target:{target.id},kind:{target.kind.value}",
                    Source.SYSTEM,
                )
            )
        return True

    async def _send(self, before: AlertTarget, token: str, locale: str) -> str | None:
        """Send the question that was just stored; on a failure what was there ``before`` counts.

        A message that never left must not end the link of one that arrived, nor count as asked.
        Two overlapping questions that both fail leave the first; a new test alert repairs that.
        """
        error = await send(self._senders, before, self._writer.question(token, locale))
        if error is not None:
            async with self._uow.locked() as tx:
                if await tx.alert_target_by_question(hash_token(token)) is not None:
                    await tx.save_alert_question(before)
        return error

    async def _open_question(
        self, target: AlertTarget, *, only_due: bool
    ) -> tuple[AlertTarget, str] | None:
        """Store a new question; return the target as it was and the token, ``None`` if gone.

        It reads the target again under the lock, so a confirmation that just came in is kept,
        and with ``only_due`` two workers never ask the same recipient twice.
        """
        now = self._clock.now()
        async with self._uow.locked() as tx:
            targets = await tx.alert_targets_of(target.organisation_id)
            stored = next((t for t in targets if t.id == target.id), None)
            if stored is None or (only_due and not question_due(stored, now, self.period)):
                return None
            asked, token = new_question(stored, now)
            await tx.save_alert_question(asked)
        return stored, token

    def _still_open(self, target: AlertTarget | None) -> bool:
        """Whether ``target`` can still answer its last question."""
        return target is not None and _open(target, self._clock.now(), self.period)
