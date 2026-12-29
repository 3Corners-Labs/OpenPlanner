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
from dataclasses import replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol

from app.domain.alert_farewell import DEFAULT_LOCALE, delivery_failure
from app.domain.alert_model import AlertTarget, RenderedAlert
from app.domain.alerts import Alert, AlertLevel
from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Outcome, Source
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
TOKEN_BYTES = 32
"""Random bytes in a link's token, written as hex: a Webex space reads ``_`` as markup."""
_PARTS = 10
"""The part of the period in which the question is open: a tenth."""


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


def confirmed_count(targets: Iterable[AlertTarget], now: datetime, period: timedelta) -> int:
    """Return how many recipients are confirmed; one address in two spellings counts once."""
    return len(
        {
            (t.kind, address_key(t.address))
            for t in targets
            if state_of(t, now, period) is RecipientState.CONFIRMED
        }
    )


def address_key(address: str) -> str:
    """Return ``address`` for comparing: capitals make no other mailbox."""
    return address.casefold()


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

    @property
    def period(self) -> timedelta:
        """How long a confirmation counts now."""
        return value_of(self._period)

    async def ask(self, target: AlertTarget, locale: str) -> str | None:
        """Ask ``target`` now, whatever it answered before; return ``None`` or the error code.

        ``removed`` when the target is gone. A confirmation there is stays as it is.
        """
        token = await self._open_question(target, only_due=False)
        if token is None:
            return "removed"
        return await send(self._senders, target, self._writer.question(token, locale))

    async def ask_again(
        self,
        targets: Sequence[AlertTarget],
        locales: Mapping[int | None, str],
        slugs: Mapping[int | None, str | None],
    ) -> int:
        """Ask who of ``targets`` is due; return how many questions went out.

        A question that cannot be sent is a system event and is not repeated: the next one comes
        at the end of the period, and from then on the portal shows the recipient as lapsed.

        Args:
            targets: The stored targets.
            locales: The language per organisation id.
            slugs: The organisation slug per organisation id, for the event.
        """
        sent = 0
        now = self._clock.now()
        for target in targets:
            if not question_due(target, now, self.period):
                continue
            token = await self._open_question(target, only_due=True)
            if token is None:
                continue  # removed, or another worker asked it
            locale = locales.get(target.organisation_id, DEFAULT_LOCALE)
            error = await send(self._senders, target, self._writer.question(token, locale))
            if error is None:
                sent += 1
                continue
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

    async def _open_question(self, target: AlertTarget, *, only_due: bool) -> str | None:
        """Store a new question for ``target`` and return its token; ``None`` when it is gone.

        It reads the target again under the lock, so a confirmation that just came in is kept,
        and with ``only_due`` two workers never ask the same recipient twice.
        """
        now = self._clock.now()
        token = secrets.token_hex(TOKEN_BYTES)
        async with self._uow.locked() as tx:
            targets = await tx.alert_targets_of(target.organisation_id)
            stored = next((t for t in targets if t.id == target.id), None)
            if stored is None or (only_due and not question_due(stored, now, self.period)):
                return None
            await tx.save_alert_question(
                replace(stored, asked_at=now, question_hash=hash_token(token))
            )
        return token

    def _still_open(self, target: AlertTarget | None) -> bool:
        """Whether ``target`` can still answer its last question."""
        return target is not None and _open(target, self._clock.now(), self.period)
