"""Proposing, approving, stopping and carrying out a heavy change (ADR 0162 step 4).

``HeldChangeService`` serves the portal and the page behind the stop link; ``HeldChangeWatch``
runs in the worker: it tells the recipients, ends the waiting time and lets old changes lapse.
Every step is an audit event that names the kind, the mode and the change's id, never what the
change holds. A change approved by the waiting time says ``without_second_person``.
"""

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from app.domain.admin import AdminService, require
from app.domain.alert_farewell import DEFAULT_LOCALE, delivery_failure
from app.domain.alert_model import AlertTarget
from app.domain.alert_recipients import AlertWriter, send
from app.domain.alerts import Alert, AlertLevel
from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Outcome
from app.domain.authorization import Permission, Principal, Role, Scope
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_changes import (
    ApprovalMode,
    HeldChange,
    HeldKind,
    HeldRequest,
    HeldState,
    new_stop_link,
    next_try,
    stop_token,
    told_platform,
    two_people,
)
from app.domain.ports import AlertSenders, Clock, Transaction, UnitOfWork
from app.domain.staff import StaffFilter, StaffMember
from app.domain.tokens import hash_token

PROPOSED = "heavy_change.proposed"
APPROVED = "heavy_change.approved"
STOPPED = "heavy_change.stopped"
CARRIED_OUT = "heavy_change.carried_out"
LAPSED = "heavy_change.lapsed"

SECOND_PERSON = "second_person"
"""Reason: another superuser approved it."""
WITHOUT_SECOND = "without_second_person"
"""Reason: the waiting time was over and nobody stopped it."""
BY_RECIPIENT = "recipient"
"""Reason: stopped with the link in a message; who pressed it is not known."""
BY_SUPERUSER = "superuser"
BY_PROPOSER = "proposer"
NOT_IN_TIME = "not_in_time"
TWO_PEOPLE_NOW = "two_people_now"
"""Reason: it waited for one administrator, and the installation wants two people since."""
INTERRUPTED = "interrupted"
"""Reason: the process stopped while the change was made, so it may or may not be."""

PERMISSION = Permission.SETTINGS_PLATFORM_MANAGE
"""What it takes to see, approve, stop and carry out; the superuser's own (ADR 0039)."""

WATCH_EVERY = timedelta(minutes=1)
"""How often the worker looks; fixed, the waiting time is the setting."""

_CARRYING = timedelta(minutes=10)
"""After this long a change that was being carried out is no longer: the process stopped."""

MAX_PER_DAY = 20
"""How many changes one person can propose in a day. Each one is a message to every recipient; a
flood would bury the one that matters. Fixed, because it holds back whoever could raise it."""
_DAY = timedelta(days=1)


@dataclass(frozen=True)
class ApprovalPolicy:
    """What the installation chose.

    Attributes:
        mode: Who approves.
        wait: The waiting time of one administrator.
        open_for: How long a change stays open for its approval, and then to be carried out.
    """

    mode: ApprovalMode
    wait: timedelta
    open_for: timedelta

    @classmethod
    def of(cls, mode: str, wait_hours: int, open_days: int) -> "ApprovalPolicy":
        """Return the policy of the three settings."""
        return cls(ApprovalMode(mode), timedelta(hours=wait_hours), timedelta(days=open_days))


class HeldChangeService:
    """The portal's side of a held change.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        admin: Authorises and audits refusals.
        policy: What the installation chose, read on each use.
        keys: The management token key, then the previous one while a rotation runs.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        policy: Callable[[], ApprovalPolicy],
        keys: Sequence[bytes],
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._policy = policy
        self._keys = tuple(keys)

    @property
    def policy(self) -> ApprovalPolicy:
        """What the installation chose, now."""
        return self._policy()

    async def propose(
        self, principal: Principal, kind: HeldKind, organisation: str | None, request: HeldRequest
    ) -> HeldChange:
        """Keep a heavy change until it is approved; the same one twice is one change.

        Raises:
            DomainError: ``setting_no_key`` without a settings key to seal it with, or
                ``held_change_limit`` above ``MAX_PER_DAY``.
        """
        policy, now = self._policy(), self._clock.now()
        async with self._uow.locked() as tx:
            if not await tx.secrets_available():
                raise DomainError(ErrorCode.SETTING_NO_KEY)
            kept = await tx.held_changes()
            for known in kept:
                if (
                    known.state.open
                    and (known.proposer, known.kind) == (principal.subject, kind)
                    and known.mode is policy.mode
                    and known.request == request
                ):
                    return known
            # A closed change is kept for at least a day, so stopping one makes no room.
            today = [c for c in kept if c.proposed_at > now - _DAY]
            if sum(c.proposer == principal.subject for c in today) >= MAX_PER_DAY:
                raise DomainError(ErrorCode.HELD_CHANGE_LIMIT)
            salt, token_hash = new_stop_link(self._keys)
            change = HeldChange(
                None,
                kind,
                organisation,
                policy.mode,
                policy.wait,
                principal.subject,
                now,
                salt,
                token_hash,
                request=request,
            )
            change = replace(change, id=await tx.add_held_change(change))
            await _audit(tx, now, principal.subject, PROPOSED, change)
        return change

    async def changes(self, principal: Principal) -> list[HeldChange]:
        """Return every change that is kept, the newest first.

        Raises:
            DomainError: ``not_permitted``.
        """
        await self._authorize(principal)
        async with self._uow.read() as tx:
            return await tx.held_changes()

    async def waiting(self, principal: Principal) -> int:
        """Return how many changes are open, for the overview; 0 for who may not see them."""
        if Role.SUPERUSER not in principal.roles:
            return 0
        async with self._uow.read() as tx:
            return await tx.count_open_held_changes()

    async def superusers(self) -> list[StaffMember]:
        """Return everybody who is or was last seen as a superuser: who may propose and approve."""
        async with self._uow.read() as tx:
            return await tx.list_staff(Scope(everything=True), StaffFilter(role=Role.SUPERUSER))

    async def approve(self, principal: Principal, change_id: int) -> None:
        """Approve a change of somebody else.

        Raises:
            DomainError: ``not_permitted``, ``held_change_gone``, or ``approval_same_person`` for
                the proposer, the same address, or an address that is not known.
        """
        await self._authorize(principal)
        now = self._clock.now()
        async with self._uow.locked() as tx:
            change = self._open(await tx.held_change(change_id), now)
            if (change.mode, change.state) != (ApprovalMode.TWO_PEOPLE, HeldState.WAITING):
                raise DomainError(ErrorCode.HELD_CHANGE_GONE)
            people = (await tx.get_staff(change.proposer), await tx.get_staff(principal.subject))
            other = two_people(*people)
            if other:
                await tx.save_held_change(
                    replace(change, state=HeldState.APPROVED, approved_at=now)
                )
                await _audit(tx, now, principal.subject, APPROVED, change, SECOND_PERSON)
        if not other:
            error = ErrorCode.APPROVAL_SAME_PERSON
            await self._admin.record(
                principal.subject,
                PERMISSION.value,
                Outcome.DENIED,
                error.value,
                change.organisation,
                detail=_detail(change),
            )
            raise DomainError(error)

    async def stop(self, principal: Principal, change_id: int) -> None:
        """Stop a change, the own or somebody else's.

        Raises:
            DomainError: ``not_permitted`` or ``held_change_gone``.
        """
        await self._authorize(principal)
        now = self._clock.now()
        async with self._uow.locked() as tx:
            change = self._open(await tx.held_change(change_id), now)
            reason = BY_PROPOSER if change.proposer == principal.subject else BY_SUPERUSER
            await _close(tx, now, principal.subject, change, HeldState.STOPPED, reason)

    async def by_link(self, token: str) -> HeldChange | None:
        """Return the open change a stop link is for; ``None`` when there is nothing to stop."""
        async with self._uow.read() as tx:
            return self._stoppable(await tx.held_change_by_token(hash_token(token)))

    async def stop_by_link(self, token: str) -> bool:
        """Stop the change the link is for; return whether there was one to stop."""
        now = self._clock.now()
        async with self._uow.locked() as tx:
            change = self._stoppable(await tx.held_change_by_token(hash_token(token)))
            if change is None:
                return False
            await _close(tx, now, SYSTEM_ACTOR, change, HeldState.STOPPED, BY_RECIPIENT)
        return True

    async def claim(self, principal: Principal, change_id: int) -> HeldChange:
        """Take an approved change to carry it out, so it is made once.

        Its request stays until ``finish`` or goes back with ``release``.

        Raises:
            DomainError: ``not_permitted``, ``held_change_gone`` (also for a request that cannot
                be opened any more), ``held_change_not_yours`` or ``held_change_waits``.
        """
        await self._authorize(principal)
        now = self._clock.now()
        async with self._uow.locked() as tx:
            change = self._open(await tx.held_change(change_id), now)
            if change.request is None or change.state is HeldState.CARRYING_OUT:
                raise DomainError(ErrorCode.HELD_CHANGE_GONE)
            if change.proposer != principal.subject:
                raise DomainError(ErrorCode.HELD_CHANGE_NOT_YOURS)
            if change.state is not HeldState.APPROVED:
                raise DomainError(ErrorCode.HELD_CHANGE_WAITS)
            await tx.save_held_change(replace(change, state=HeldState.CARRYING_OUT, claimed_at=now))
        return change

    async def finish(self, change: HeldChange) -> None:
        """Note that a claimed change was made, and delete what it held."""
        now = self._clock.now()
        reason = SECOND_PERSON if change.mode is ApprovalMode.TWO_PEOPLE else WITHOUT_SECOND
        async with self._uow.locked() as tx:
            await _close(tx, now, change.proposer, change, HeldState.CARRIED_OUT, reason)

    async def release(self, change: HeldChange) -> None:
        """Put a claimed change back that was refused, so it can be tried again.

        One that was stopped in the meantime stays stopped.
        """
        async with self._uow.locked() as tx:
            stored = await tx.held_change(change.id or 0)
            if stored is not None and stored.state is HeldState.CARRYING_OUT:
                await tx.save_held_change(
                    replace(stored, state=HeldState.APPROVED, claimed_at=None)
                )

    async def _authorize(self, principal: Principal) -> None:
        """Let a superuser through and nobody else."""
        require(await self._admin.authorize(principal, PERMISSION))
        if Role.SUPERUSER not in principal.roles:
            raise DomainError(ErrorCode.NOT_PERMITTED)

    def _open(self, change: HeldChange | None, now: datetime) -> HeldChange:
        """Return ``change`` when it can still happen.

        One that asked for less than the installation asks now is over: it is proposed again.
        """
        policy = self._policy()
        if (
            change is None
            or not change.state.open
            or now >= change.lapses_at(policy.open_for)
            or outgrown(change, policy)
        ):
            raise DomainError(ErrorCode.HELD_CHANGE_GONE)
        return change

    def _stoppable(self, change: HeldChange | None) -> HeldChange | None:
        """Return ``change`` when there is something to stop."""
        return change if change is not None and change.state.open else None


def outgrown(change: HeldChange, policy: ApprovalPolicy) -> bool:
    """Whether ``change`` waits for one administrator while the installation wants two people."""
    return policy.mode is ApprovalMode.TWO_PEOPLE and change.mode is not ApprovalMode.TWO_PEOPLE


class HeldChangeWatch:
    """The worker's side: tells the recipients, ends the wait and closes what is over.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        senders: The sender of an alert target.
        writer: Writes the message out.
        policy: What the installation chose, read on each run.
        keys: The management token key, then the previous one while a rotation runs.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        senders: AlertSenders,
        writer: AlertWriter,
        policy: Callable[[], ApprovalPolicy],
        keys: Sequence[bytes],
    ) -> None:
        """Store the collaborators; the first run is on the first ask."""
        self._uow = uow
        self._clock = clock
        self._senders = senders
        self._writer = writer
        self._policy = policy
        self._keys = tuple(keys)
        self._ran_at: datetime | None = None

    async def run(self) -> None:
        """Look at every kept change when a run is due."""
        now = self._clock.now()
        if self._ran_at is not None and now - self._ran_at < WATCH_EVERY:
            return
        self._ran_at = now
        async with self._uow.read() as tx:
            changes = await tx.held_changes()
            if not changes:
                return
            targets = await tx.all_alert_targets()
            organisations = await tx.list_organisations(Scope(everything=True))
        ids: dict[str | None, int | None] = {o.slug: o.id for o in organisations}
        ids[None] = None
        locales: dict[int | None, str] = {o.id: o.default_locale for o in organisations}
        for change in changes:
            if change.state.open:
                await self._tell(change, targets, ids, locales, now)
            await self._settle(change, now)

    async def _tell(
        self,
        change: HeldChange,
        targets: Sequence[AlertTarget],
        ids: Mapping[str | None, int | None],
        locales: Mapping[int | None, str],
        now: datetime,
    ) -> None:
        """Send the message to every recipient that did not get it yet.

        The platform's recipients and those of the organisation it is about, whatever level they
        take. Who fails is tried again, so a mail server that is away for a moment keeps nobody
        in the dark.
        """
        if change.tell_at is not None and now < change.tell_at:
            return
        owners = (None, ids.get(change.organisation))
        left = [t for t in targets if t.organisation_id in owners and t.id not in change.told]
        if not left:
            return
        token = stop_token(self._keys, change.salt, change.token_hash)
        errors = await asyncio.gather(
            *(
                send(
                    self._senders,
                    t,
                    self._writer.held(
                        change, token, locales.get(t.organisation_id, DEFAULT_LOCALE)
                    ),
                )
                for t in left
            )
        )
        reached = [t.id for t, error in zip(left, errors, strict=True) if error is None and t.id]
        platform = [t.id for t in targets if t.organisation_id is None and t.id]
        alert = Alert(
            PROPOSED, AlertLevel.WARNING, PROPOSED, change.organisation, None, "", now, now
        )
        async with self._uow.locked() as tx:
            stored = await tx.held_change(change.id or 0)
            for target, error in zip(left, errors, strict=True):
                if error is not None:
                    await tx.add_audit_event(delivery_failure(target, alert, error, now))
            if stored is None or not stored.state.open:
                return  # stopped while the messages went out
            told = tuple(sorted({*stored.told, *reached}))
            failed = len(reached) < len(left)
            tries = stored.tries + 1 if failed else 0
            first = now if told_platform(told, platform) else None
            await tx.save_held_change(
                replace(
                    stored,
                    told=told,
                    told_at=stored.told_at or first,
                    tries=tries,
                    tell_at=next_try(tries, now) if failed else None,
                )
            )

    async def _settle(self, seen: HeldChange, now: datetime) -> None:
        """End the waiting time, close a change that is over and delete an old one."""
        policy = self._policy()
        async with self._uow.locked() as tx:
            change = await tx.held_change(seen.id or 0)
            if change is None:
                return
            if change.closed_at is not None:
                if now >= change.closed_at + policy.open_for:
                    await tx.delete_held_change(change.id or 0)
            elif change.claimed_at is not None:
                if now >= change.claimed_at + _CARRYING:
                    await _close(tx, now, SYSTEM_ACTOR, change, HeldState.INTERRUPTED, INTERRUPTED)
            elif now >= change.lapses_at(policy.open_for) or outgrown(change, policy):
                why = TWO_PEOPLE_NOW if outgrown(change, policy) else NOT_IN_TIME
                await _close(tx, now, SYSTEM_ACTOR, change, HeldState.LAPSED, why)
            elif (
                change.state is HeldState.WAITING
                and change.ripe_at is not None
                and now >= change.ripe_at
            ):
                await tx.save_held_change(
                    replace(change, state=HeldState.APPROVED, approved_at=now)
                )
                await _audit(tx, now, SYSTEM_ACTOR, APPROVED, change, WITHOUT_SECOND)


_CLOSING = {
    HeldState.STOPPED: STOPPED,
    HeldState.CARRIED_OUT: CARRIED_OUT,
    HeldState.LAPSED: LAPSED,
    HeldState.INTERRUPTED: LAPSED,
}
"""The event of each way a change is over."""


def _detail(change: HeldChange) -> str:
    """Return what an event says of a change: codes and its id."""
    return f"change:{change.id},kind:{change.kind.value},mode:{change.mode.value}"


async def _close(
    tx: Transaction,
    now: datetime,
    actor: str,
    change: HeldChange,
    state: HeldState,
    reason: str,
) -> None:
    """Close ``change`` as ``state``, delete what it held and write the event."""
    await tx.save_held_change(change.closed(state, now))
    await _audit(tx, now, actor, _CLOSING[state], change, reason)


async def _audit(
    tx: Transaction, now: datetime, actor: str, action: str, change: HeldChange, reason: str = ""
) -> None:
    """Write the event of one step."""
    await tx.add_audit_event(
        AuditEvent(
            now,
            actor,
            action,
            Outcome.SUCCESS,
            reason,
            change.organisation,
            None,
            _detail(change),
        )
    )
