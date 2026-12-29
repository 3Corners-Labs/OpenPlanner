"""Alerts delivered outside the portal: targets, repeat and dedupe, retry (ADR 0082 point 9).

The alert itself is ADR 0061's: the open streak of a condition event (``app.domain.alerts``).
This module sends it to *alert targets*: an email address or a Webex space, per scope (the
platform's targets get the platform's alerts, an organisation's targets its own), each with a
minimum level.

    open alerts (all rules, all scopes) ─► per target in reach, at its level or above
        ─► never sent this streak, or ``alert_repeat_hours`` since the last send ─► send
        ─► else counted (``suppressed``) and named in the next message
        ─► a failed send is retried after 1, 5 and 15 minutes, then waits for the repeat;
           each failure is the system event ``alert.delivery_failed``, never an alert itself

A *signal* (ADR 0156) happened, it does not last: it goes out again only when it happened again
since the last message, at most every ``alert_repeat_hours``. An organisation's signal goes to
the platform's targets as well when no target of its own takes it, or when each one that does has
used up its retries (``recipients``): a warning about a possible leak must not end at a broken
address.

A test alert asks its recipient to confirm, and the worker asks again in time
(``app.domain.alert_recipients``, ADR 0162).

What goes out holds codes only: level, source action, reason, organisation and group slugs,
counts, the version and a link into the portal (ADR 0082 point 10). Never a participant's data.
"""

import re
from collections.abc import Callable, Container, Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.admin import AdminService, record_change, require
from app.domain.alert_farewell import DEFAULT_LOCALE, Farewell, delivery_failure
from app.domain.alert_model import AlertChannelKind, AlertTarget, DeliveryState
from app.domain.alert_recipients import AlertWriter, Coverage, RecipientCheck, send
from app.domain.alerts import (
    RULES_BY_ACTION,
    Alert,
    AlertLevel,
    condition_events,
    open_alerts,
    reports_since,
)
from app.domain.authorization import Permission, Principal, Role, Scope
from app.domain.errors import DomainError, ErrorCode
from app.domain.job_plan import BACKOFF
from app.domain.ports import AlertSenders, BotTokenStore, Clock, Transaction, UnitOfWork
from app.domain.protection_watch import (
    ALERT_BOT,
    ALERT_TARGET,
    weakened,
)
from app.domain.staff import StaffFilter, StaffStatus
from app.domain.tunable import value_of

MAX_TARGETS = 10
"""Targets per scope at most (ADR 0082 *Settings*); a fixed bound, not a setting."""
BOT_TOKEN = re.compile(r"^[A-Za-z0-9_.-]{20,400}$")
"""A Webex bot's access token: letters, digits, ``_``, ``.``, ``-``; never logged or shown."""
RETRY_AFTER = BACKOFF
"""Waits before the retries of a failed delivery: the jobs' backoff (ADR 0068); after the last
retry the delivery waits for the repeat interval."""
NOTIFY_EVERY = timedelta(minutes=1)
"""How often the worker delivers due alerts; fixed, the repeat is the setting."""


def takes(target: AlertTarget, alert: Alert) -> bool:
    """Whether ``target`` gets ``alert``: its level is at least the target's minimum.

    A rule with ``any_level`` passes that minimum by (ADR 0162).
    """
    rule = RULES_BY_ACTION.get(alert.action)
    return (rule is not None and rule.any_level) or alert.level.rank >= AlertLevel(
        target.min_level
    ).rank


def recipients(
    alert: Alert,
    targets: Sequence[AlertTarget],
    slugs: Mapping[int | None, str | None],
    failing: Container[int],
) -> list[AlertTarget]:
    """Return the targets that get ``alert`` (the one routing rule).

    Those of its own scope that take it. An organisation's signal goes to the platform's as well
    when none of these works (ADR 0156), and so does a condition whose rule says ``platform_too``.

    Args:
        alert: The open alert.
        targets: Every stored target.
        slugs: The organisation slug per organisation id, ``None`` (the platform) included; a
            target of an unknown organisation gets nothing.
        failing: Ids of the targets that used up their retries for this alert.
    """
    taking = [t for t in targets if t.organisation_id in slugs and takes(t, alert)]
    own = [t for t in taking if slugs[t.organisation_id] == alert.organisation]
    rule = RULES_BY_ACTION.get(alert.action)
    shared = alert.signal or (rule is not None and rule.platform_too)
    if not shared or alert.organisation is None or any(_id(t) not in failing for t in own):
        return own
    return [*own, *(t for t in taking if t.organisation_id is None)]


class Action(StrEnum):
    """What the notifier does with one alert for one target now."""

    SEND = "send"
    WAIT = "wait"


def step(alert: Alert, state: DeliveryState | None, now: datetime, repeat: timedelta) -> Action:
    """Return whether ``alert``, open or held for this target, is sent to it now.

    A new streak or a higher level (a new token) goes out at once. The same one again only
    after ``repeat`` since it was last sent. A failed delivery waits for its ``retry_at``.
    A signal goes out again once ``repeat`` passed, and only if it happened again since then.
    """
    if state is None:
        return Action.SEND
    if state.retry_at is not None:
        return Action.SEND if now >= state.retry_at else Action.WAIT
    told = state.token == alert.report_token
    rested = state.sent_at is not None and now - state.sent_at >= repeat
    if alert.signal:
        return Action.SEND if rested and not told else Action.WAIT
    return Action.SEND if rested or not told else Action.WAIT


def outcome(
    state: DeliveryState, alert: Alert, sent: bool, now: datetime, repeat: timedelta
) -> DeliveryState:
    """Return the state after a try: sent, the next retry, or (retries used up) the repeat."""
    if sent:
        return replace(state, token=alert.report_token, sent_at=now, attempts=0, retry_at=None)
    attempts = state.attempts + 1
    wait = RETRY_AFTER[attempts - 1] if attempts <= len(RETRY_AFTER) else repeat
    return replace(state, token=alert.report_token, attempts=attempts, retry_at=now + wait)


def _exhausted(state: DeliveryState) -> bool:
    """Whether the pending delivery failed on its first try and on every retry."""
    return state.attempts > len(RETRY_AFTER)


class AlertNotifier:
    """Sends the open alerts to their targets, at most every ``NOTIFY_EVERY``.

    The worker asks it on every loop; it decides itself when a run is due, like the watches.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        senders: The sender of a target (``AlertSenders``); ``None`` when it has none.
        compose: Writes an alert out: ``compose(alert, target, reports, locale)``, in the
            default locale of the target's organisation (Dutch for the platform's), ``reports``
            being the condition's reports since the previous message.
        repeat: How long before a lasting alert is sent again (``alert_repeat_hours``).
        signal_open: How long a signal stays open after its latest event
            (``signal_open_hours``).
        depth: How many of the newest events per action are read (``alert_events_read``).
        confirm_period: How long a recipient's confirmation counts
            (``alert_recipient_confirm_days``); each run asks again who is due.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        senders: AlertSenders,
        compose: AlertWriter,
        repeat: timedelta | Callable[[], timedelta],
        signal_open: timedelta | Callable[[], timedelta],
        depth: int | Callable[[], int],
        confirm_period: timedelta | Callable[[], timedelta],
    ) -> None:
        """Store the collaborators; the first run is on the first ask."""
        self._uow = uow
        self._clock = clock
        self._senders = senders
        self._compose = compose
        self._repeat = repeat
        self._signal_open = signal_open
        self._depth = depth
        self._check = RecipientCheck(uow, clock, senders, compose, confirm_period)
        self._ran_at: datetime | None = None

    async def run(self) -> int | None:
        """Deliver what is due when a run is due; return how many went out, ``None`` if not.

        The alerts first, then the question to recipients whose confirmation ends.
        """
        now = self._clock.now()
        if self._ran_at is not None and now - self._ran_at < NOTIFY_EVERY:
            return None
        self._ran_at = now
        repeat = value_of(self._repeat)
        async with self._uow.read() as tx:
            events = await condition_events(tx, RULES_BY_ACTION, value_of(self._depth))
            targets = await tx.all_alert_targets()
            organisations = await tx.list_organisations(Scope(True))
            states = {(s.target_id, s.key): s for s in await tx.alert_delivery_states()}
        stays = value_of(self._signal_open)
        slugs: dict[int | None, str | None] = {None: None}
        slugs.update((o.id, o.slug) for o in organisations)
        locales: dict[int | None, str] = {o.id: o.default_locale for o in organisations}
        sent = 0
        for alert in open_alerts(events, now, stays, held=repeat):
            failing = {i for (i, key), s in states.items() if key == alert.key and _exhausted(s)}
            for target in recipients(alert, targets, slugs, failing):
                state = states.get((_id(target), alert.key))
                closed = alert.signal and now - alert.latest >= stays
                if closed and state is None and not failing:
                    continue  # a new target hears nothing of the past, unless others failed
                if step(alert, state, now, repeat) is Action.WAIT:
                    continue
                locale = locales.get(target.organisation_id, DEFAULT_LOCALE)
                since = state.sent_at if state and state.sent_at else alert.since
                reports = reports_since(events, alert, since) if state and state.sent_at else 0
                sent += await self._deliver(target, alert, state, now, repeat, locale, reports)
        return sent + await self._check.ask_again(targets, locales, slugs)

    async def _deliver(
        self,
        target: AlertTarget,
        alert: Alert,
        state: DeliveryState | None,
        now: datetime,
        repeat: timedelta,
        locale: str,
        reports: int,
    ) -> int:
        """Send ``alert`` to ``target`` and store the outcome; return 1 when it went out."""
        error = await send(self._senders, target, self._compose(alert, target, reports, locale))
        base = state or DeliveryState(_id(target), alert.key, alert.report_token)
        async with self._uow.locked() as tx:
            await tx.save_alert_delivery(outcome(base, alert, error is None, now, repeat))
            if error is not None:
                await tx.add_audit_event(delivery_failure(target, alert, error, now))
        return 1 if error is None else 0


class AlertTargetService:
    """Application service for the alert targets of the platform and of an organisation.

    The platform's targets need ``settings.platform.manage``, an organisation's
    ``integrations.manage`` on it (ADR 0082 *Settings*); every change and every test alert is
    audited with the target's id and kind, never its address. Taking a target or the bot away
    is also a signal to the targets that are left, and the one that loses its alerts gets a last
    message about it (ADR 0162), so nobody is removed in silence.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        admin: Authorises and audits refusals.
        senders: The sender of a target, for the test alert.
        compose: Writes the last message and the test alert out.
        confirm_period: How long a recipient's confirmation counts.
        bots: The sealed bot tokens; ``None`` without a settings key (no secrets kept).
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        senders: AlertSenders,
        compose: AlertWriter,
        confirm_period: timedelta | Callable[[], timedelta],
        bots: BotTokenStore | None = None,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._bots = bots
        self.farewell = Farewell(uow, clock, senders, compose)
        self.check = RecipientCheck(uow, clock, senders, compose, confirm_period)

    async def has_bot(self, principal: Principal, organisation: str | None) -> bool | None:
        """Return whether the scope has a bot token; ``None`` when none can be kept.

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        organisation_id, _ = await self._authorize(principal, organisation)
        return await self._bots.has_token(organisation_id) if self._bots else None

    async def set_bot(
        self, principal: Principal, organisation: str | None, token: str | None
    ) -> None:
        """Store or, with ``None``, remove the scope's bot token; audited without the token.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``, ``integration_not_ready``
                (no settings key) or ``invalid_configuration`` naming ``bot_token``.
        """
        organisation_id, permission = await self._authorize(principal, organisation)
        if self._bots is None:
            raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "settings_key")
        if token is not None and not BOT_TOKEN.fullmatch(token):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "bot_token")
        now = self._clock.now()
        replaced = await self._bots.has_token(organisation_id)
        what = f"alert_bot.{'replaced' if token else 'removed'}"
        # The audit event first: a token that changed without one is worse than an event of a
        # change that then failed (and the admin sees the failure).
        async with self._uow.locked() as tx:
            action = "set" if token else "remove"
            await record_change(
                tx, now, principal, permission, organisation, None, f"alert_bot.{action}"
            )
            if replaced:
                await tx.add_audit_event(
                    weakened(now, principal.subject, ALERT_BOT, what, organisation)
                )
            targets = await tx.alert_targets_of(organisation_id) if replaced else []
        spaces = [t for t in targets if t.kind is AlertChannelKind.WEBEX_SPACE]
        held = await self.farewell.hold(spaces)  # the old bot
        await self._bots.save(organisation_id, token, now)
        await self.farewell.tell(held, organisation, ALERT_BOT)

    async def targets(self, principal: Principal, organisation: str | None) -> list[AlertTarget]:
        """Return the targets of the platform (``None``) or of ``organisation``.

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        organisation_id, _ = await self._authorize(principal, organisation)
        async with self._uow.read() as tx:
            return await tx.alert_targets_of(organisation_id)

    async def proposal(self, principal: Principal) -> str | None:
        """Return the address to propose as a recipient of the platform's alerts.

        The first superuser who logged in, still has that role and has a verified address
        (ADR 0162 point 4); ``None`` without one, or when that address is a target already.

        Raises:
            DomainError: ``not_permitted``.
        """
        await self._authorize(principal, None)
        async with self._uow.read() as tx:
            staff = await tx.list_staff(Scope(everything=True), StaffFilter(role=Role.SUPERUSER))
            targets = await tx.alert_targets_of(None)
        known = [m for m in staff if m.email and m.status is StaffStatus.ACTIVE]
        first = min(known, key=lambda m: m.first_seen_at, default=None)
        if first is None or first.email is None:
            return None
        try:
            proposed = AlertTarget(None, None, AlertChannelKind.EMAIL, first.email)
        except DomainError:  # a login can have an address that takes no alerts (admin@localhost)
            return None
        return None if proposed.mailbox in {t.mailbox for t in targets} else first.email

    async def coverage(self, principal: Principal) -> Coverage:
        """Return how many recipients of the platform's alerts are confirmed (ADR 0162).

        Raises:
            DomainError: ``not_permitted``.
        """
        return self.check.coverage(await self.targets(principal, None))

    async def add(
        self,
        principal: Principal,
        organisation: str | None,
        kind: str,
        address: str,
        min_level: str,
    ) -> int:
        """Store a target for the platform or ``organisation``; at most ``MAX_TARGETS``.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or
                ``invalid_configuration`` naming ``kind``, ``address``, ``min_level`` or
                ``targets`` (limit reached).
        """
        organisation_id, permission = await self._authorize(principal, organisation)
        if kind not in {k.value for k in AlertChannelKind}:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "kind")
        target = AlertTarget(None, organisation_id, AlertChannelKind(kind), address, min_level)
        async with self._uow.locked() as tx:
            existing = await tx.alert_targets_of(organisation_id)
            if any(t.mailbox == target.mailbox for t in existing):
                raise DomainError(ErrorCode.ALERT_TARGET_TAKEN, "address")
            if len(existing) >= MAX_TARGETS:
                raise DomainError(ErrorCode.INVALID_CONFIGURATION, "targets")
            target_id = await tx.add_alert_target(target)
            await record_change(
                tx,
                self._clock.now(),
                principal,
                permission,
                organisation,
                None,
                f"alert_target.add,id:{target_id},kind:{target.kind.value}",
            )
        return target_id

    async def remove(self, principal: Principal, organisation: str | None, target_id: int) -> None:
        """Remove one target of the platform or ``organisation``, and tell it so.

        The message goes out after the removal is stored: a broken address never keeps a target
        in place, and the failure is on record.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or ``invalid_configuration``
                naming ``target`` (not one of this scope).
        """
        organisation_id, permission = await self._authorize(principal, organisation)
        now, what = self._clock.now(), f"alert_target.{target_id}.removed"
        async with self._uow.locked() as tx:
            target = await self._target(tx, organisation_id, target_id)
            await tx.delete_alert_target(target_id)
            await record_change(
                tx,
                now,
                principal,
                permission,
                organisation,
                None,
                f"alert_target.remove,id:{target_id}",
            )
            await tx.add_audit_event(
                weakened(now, principal.subject, ALERT_TARGET, what, organisation)
            )
        await self.farewell.tell(await self.farewell.hold([target]), organisation, ALERT_TARGET)

    async def send_test(
        self, principal: Principal, organisation: str | None, target_id: int
    ) -> str | None:
        """Send a test alert to one target now; return ``None`` or the error code.

        It holds the link by which the recipient confirms that the alerts arrive (ADR 0162);
        the portal never shows that link. The outcome is audited
        (``alert_target.test``) with the target's id and the code.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or
                ``invalid_configuration`` naming ``target``.
        """
        organisation_id, permission = await self._authorize(principal, organisation)
        async with self._uow.read() as tx:
            target = await self._target(tx, organisation_id, target_id)
            owner = await tx.get_organisation(organisation) if organisation else None
        now = self._clock.now()
        error = await self.check.ask(target, owner.default_locale if owner else DEFAULT_LOCALE)
        async with self._uow.locked() as tx:
            await record_change(
                tx,
                now,
                principal,
                permission,
                organisation,
                None,
                f"alert_target.test,id:{target_id},outcome:{error or 'sent'}",
            )
        return error

    async def _authorize(
        self, principal: Principal, organisation: str | None
    ) -> tuple[int | None, Permission]:
        """Authorise for the scope; return the organisation's id (``None``) and the permission."""
        if organisation is None:
            require(await self._admin.authorize(principal, Permission.SETTINGS_PLATFORM_MANAGE))
            return None, Permission.SETTINGS_PLATFORM_MANAGE
        permission = Permission.INTEGRATIONS_MANAGE
        return await self._admin.authorize_organisation(principal, permission, organisation), (
            permission
        )

    async def _target(
        self, tx: Transaction, organisation_id: int | None, target_id: int
    ) -> AlertTarget:
        """Return the target ``target_id`` of the scope, or refuse naming ``target``."""
        for target in await tx.alert_targets_of(organisation_id):
            if target.id == target_id:
                return target
        raise DomainError(ErrorCode.INVALID_CONFIGURATION, "target")


def _id(target: AlertTarget) -> int:
    """Return a stored target's id."""
    if target.id is None:  # pragma: no cover - targets are read from the database
        raise ValueError("target is not stored")
    return target.id
