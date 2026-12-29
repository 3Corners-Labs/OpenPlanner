"""Alerts: conditions and signals that ask an administrator to act now (ADR 0061 §7, OV-6).

An alert is not a table of its own. A watch that notices a condition records a system event
when it starts (``failure``) and when it ends (``success``); the alert is the open streak of
such a *condition event*: its latest event is a failure. The register ``ALERT_RULES`` names the
condition events, the level each reason means (``warning`` or ``outage``) and the permission
whose reach decides who sees it (ADR 0014). One derived condition has no event, because the
process that would write it is the one that stopped: the worker's heartbeat (``outage``).

    system events (newest per action, inside the reader's scope)
        ─► per key (action, organisation, group, subject): failures since the last success
        ─► Alert(level, reason, since = first failure of the streak, latest event)
    worker heartbeat older than its limit ─► Alert(outage), platform reach only

A *signal* (ADR 0156) is the other kind: something that happened, not something that lasts,
such as one person opening many participants' contact details. Nothing ever reports its end, so
``SIGNAL_RULES`` is a register of its own: a signal is open from its event until
``signal_open_hours`` passed without another one, whatever the event's outcome.

    signal events ─► per key: a quiet period of ``signal_open_hours`` starts a new streak
        ─► open while now - latest is shorter ─► Alert, like any other

What happens with an alert is the reader's choice (``PopupChoice``): the banner shows the
outages on every admin page until they end, unless closed for that streak
(``Alert.token``); pop-ups on the overview show the levels the admin chose.

Alerts carry codes only (action, reason, slugs, a moment): never a participant's data.
"""

import hashlib
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from app.domain.activity_alert import REVEALS_ALERT
from app.domain.alert_model import AlertChannelKind, AlertTarget
from app.domain.api_access import MISUSE_EVENT
from app.domain.audit import AuditEvent, AuditFilter, Outcome, Source
from app.domain.authorization import (
    LEVELS,
    Level,
    Permission,
    Principal,
    Scope,
    Target,
    decide,
    scope_for,
)
from app.domain.channels import ChannelKind
from app.domain.connection_health import HEALTH_EVENT as CONNECTION_HEALTH
from app.domain.connection_health import WEBHOOKS_MISSING, HealthState
from app.domain.flow_check import FLOW_EVENT
from app.domain.integration_check import CHECK_EVENT
from app.domain.log_destinations import HEALTH_EVENT
from app.domain.participant_contact import PROOF_EVENT
from app.domain.ports import Clock, Transaction, UnitOfWork
from app.domain.protection_watch import PROTECTION_WEAKENED
from app.domain.public_address import EVENT as ADDRESS_EVENT
from app.domain.retention_sweep import HELD_TWICE, SWEPT
from app.domain.security_log import TENANT_BOUNDARY, WAF_BURST
from app.domain.settings_registry import lookup
from app.domain.storage import FREE_SPACE_CRITICAL, STORAGE_EVENT
from app.domain.tls import EVENT as CERTIFICATE_EVENT
from app.domain.tls import Finding
from app.domain.worker_check import is_fresh

FALLBACK_EVENT = "dispatch.fallback"
"""System event of a group's fallback to the own queue (ADR 0082 point 11); written by
``app.domain.fallback``, which imports it from here."""

QUEUE_WAIT_EVENT = "queue.wait"
"""System event of a group's longest wait crossing ``queue_wait_warning_minutes`` (OV-7)."""

QUEUE_WAIT_OVER = "wait_over_warning"
"""Reason of a ``queue.wait`` failure: the longest wait is above the warning threshold."""

RECOVERY_EVENT = "requests.recovery"
"""System event of a service with work in recovery (ADR 0121 step 5e): a failure while any
exists, a success once none is left; written by ``app.domain.request_recovery``."""

RECOVERY_REASON = "recovery_required"
"""Reason of a ``requests.recovery`` failure."""

BOOKING_WAVE_EVENT = "booking.wave"
"""System event of a service with far more new bookings than usual (ADR 0160): a failure when it
starts, a success when it is over; written by ``app.domain.booking_wave``."""

BOOKING_WAVE_REASON = "far_above_usual"
"""Reason of a ``booking.wave`` failure."""

WORKER_ALERT = "worker.heartbeat"
"""Action of the derived alert of a stale worker heartbeat; never stored as an event."""

WORKER_STALE = "stale"
"""Reason of the worker alert."""

TOKEN_LENGTH = 16
"""Hex characters of ``Alert.token``."""

WITNESS_DEPTH = 10_000
"""How many events of a weakened protection are read at least. Fixed on purpose: a lower value
would let many changes hide one (ADR 0162)."""

MAX_DISMISSED = 20
"""Closed banner alerts remembered per session; the oldest is forgotten first."""


class AlertLevel(StrEnum):
    """How urgent an alert is, from least to most."""

    INFO = "info"
    WARNING = "warning"
    OUTAGE = "outage"

    @property
    def rank(self) -> int:
        """Position from least (0) to most urgent."""
        return tuple(AlertLevel).index(self)


class PopupChoice(StrEnum):
    """Which alerts may pop up for an admin (ADR 0061 §7), from the profile menu."""

    ALL = "all"
    WARNINGS = "warnings"
    OUTAGES = "outages"
    OFF = "off"


_POPUP_FLOOR: dict[PopupChoice, AlertLevel | None] = {
    PopupChoice.ALL: AlertLevel.INFO,
    PopupChoice.WARNINGS: AlertLevel.WARNING,
    PopupChoice.OUTAGES: AlertLevel.OUTAGE,
    PopupChoice.OFF: None,
}


def lowest_popup(choice: str) -> AlertLevel | None:
    """Return the least urgent level that pops up under ``choice`` (``None``: nothing does).

    An unknown choice counts as the default, ``warnings``.
    """
    known = choice if choice in set(PopupChoice) else PopupChoice.WARNINGS
    return _POPUP_FLOOR[PopupChoice(known)]


@dataclass(frozen=True)
class AlertRule:
    """One event that raises an alert (a condition's failure or a signal) and what it means.

    Attributes:
        action: The system event action.
        permission: Whose reach shows the alert; a group-level permission follows the event's
            group, a global one shows platform events to whoever holds it.
        outage: Reasons that make the alert an outage; any other failure is a warning.
        subject: The ``detail`` key that tells two conditions of one action apart (a log
            destination, an address); empty when the organisation and group are enough.
        platform_too: Whether the platform's targets get an organisation's alert when none of
            its own works, as they do for every signal (``alert_delivery.recipients``).
        any_level: Whether a target gets it whatever its minimum level: a warning about the
            alerts themselves must not be lost on somebody who takes outages only.
    """

    action: str
    permission: Permission
    outage: frozenset[str] = frozenset()
    subject: str = ""
    platform_too: bool = False
    any_level: bool = False

    def level_of(self, reason: str) -> AlertLevel:
        """Return the level of a failure with ``reason``."""
        return AlertLevel.OUTAGE if reason in self.outage else AlertLevel.WARNING


ALERT_RULES: tuple[AlertRule, ...] = (
    # ADR 0040: the data volume; a full disk stops bookings and the audit log.
    AlertRule(STORAGE_EVENT, Permission.SETTINGS_PLATFORM_VIEW, frozenset({FREE_SPACE_CRITICAL})),
    # ADR 0064/0065: a certificate that browsers refuse stops every participant.
    AlertRule(
        CERTIFICATE_EVENT,
        Permission.SETTINGS_PLATFORM_VIEW,
        frozenset(
            {
                Finding.EXPIRED.value,
                Finding.NOT_YET_VALID.value,
                Finding.UNTRUSTED.value,
                Finding.NAME_MISMATCH.value,
            }
        ),
    ),
    # ADR 0086: the public or webhook address does not come back to this installation.
    AlertRule(ADDRESS_EVENT, Permission.SETTINGS_PLATFORM_VIEW, subject="address"),
    # ADR 0085: a log destination stopped accepting lines.
    AlertRule(HEALTH_EVENT, Permission.SETTINGS_PLATFORM_VIEW, subject="destination"),
    # ADR 0102: personal data past its retention could not be deleted.
    AlertRule(SWEPT, Permission.SETTINGS_PLATFORM_VIEW),
    # ADR 0123 point 8: a booking held by a contact-center task and the own queue at once.
    AlertRule(HELD_TWICE, Permission.SETTINGS_PLATFORM_VIEW),
    # ADR 0065: the automatic check of a group's integration chain fails.
    AlertRule(CHECK_EVENT, Permission.AUDIT_VIEW),
    # ADR 0139 point 12: the synthetic booking of the test group failed at a step.
    AlertRule(FLOW_EVENT, Permission.AUDIT_VIEW),
    # ADR 0061 OV-7: participants wait longer than the organisation's warning threshold.
    AlertRule(QUEUE_WAIT_EVENT, Permission.QUEUE_WORK),
    # ADR 0082 point 7: a connection of the organisation is degraded (warning) or down.
    AlertRule(
        CONNECTION_HEALTH, Permission.AUDIT_VIEW, frozenset({HealthState.DOWN.value}), "platform"
    ),
    # ADR 0082 point 6: the reconcile found states the webhooks did not bring.
    AlertRule(WEBHOOKS_MISSING, Permission.AUDIT_VIEW),
    # ADR 0082 point 11: a group falls back to its own queue; its team must work it.
    AlertRule(FALLBACK_EVENT, Permission.QUEUE_WORK),
    # ADR 0121 step 5e: started work passed its deadline and still holds a unit of its pool;
    # whoever supervises the queue (who may view its bookings) completes it.
    AlertRule(RECOVERY_EVENT, Permission.BOOKINGS_VIEW),
    # ADR 0160: far more new bookings than usual, perhaps a bot; a planner cancels bookings.
    AlertRule(BOOKING_WAVE_EVENT, Permission.BOOKINGS_MANAGE, platform_too=True),
)
"""Every condition event that raises an alert; a test checks that each watch writes one."""

SIGNAL_RULES: tuple[AlertRule, ...] = (
    # ADR 0044 §2: one person asked for many participants' contact details within an hour.
    AlertRule(REVEALS_ALERT.action, Permission.AUDIT_VIEW),
    # ADR 0138 point 6: the second lock refused a row of another organisation.
    AlertRule(TENANT_BOUNDARY, Permission.SETTINGS_PLATFORM_VIEW),
    # ADR 0129 step 4: one caller had many findings of the proxy's WAF.
    AlertRule(WAF_BURST, Permission.SETTINGS_PLATFORM_VIEW),
    # ADR 0158: the platform ended a person's sessions, or a machine client's tokens.
    AlertRule(PROOF_EVENT, Permission.AUDIT_VIEW),
    AlertRule(MISUSE_EVENT, Permission.SETTINGS_PLATFORM_VIEW, subject="client"),
    # ADR 0162: somebody took away a log destination, an alert target or the route of the alerts.
    AlertRule(PROTECTION_WEAKENED, Permission.AUDIT_VIEW, subject="at", any_level=True),
)
"""Every event that raises an alert by itself (ADR 0156). The ``subject`` is never a person:
the alert's key is stored per delivery."""

RULES_BY_ACTION = {rule.action: rule for rule in (*ALERT_RULES, *SIGNAL_RULES)}

WORKER_RULE = AlertRule(WORKER_ALERT, Permission.SETTINGS_PLATFORM_VIEW, frozenset({WORKER_STALE}))
"""The derived heartbeat alert: no worker means no messages, meetings or deletions."""


@dataclass(frozen=True)
class Alert:
    """One open alert.

    Attributes:
        action: The condition event's action (or ``WORKER_ALERT``).
        level: How urgent it is now (from the latest failure).
        reason: The reason code of the latest failure.
        organisation: The organisation slug, for an alert about one.
        group: The group slug, for an alert about one.
        subject: What the ``AlertRule.subject`` key named, if anything.
        since: When this streak of failures started.
        latest: When the condition was last reported.
        detail: The latest event's detail (counts and codes only).
        trace_id: The latest event's trace, for the link to its chain in the log.
        signal: Whether it is a signal: it happened and closes by itself (ADR 0156).
    """

    action: str
    level: AlertLevel
    reason: str
    organisation: str | None
    group: str | None
    subject: str
    since: datetime
    latest: datetime
    detail: str = ""
    trace_id: str = ""
    signal: bool = False

    @property
    def key(self) -> str:
        """Which condition this is, the same across its streaks."""
        return "|".join((self.action, self.organisation or "", self.group or "", self.subject))

    @property
    def token(self) -> str:
        """A short id of this streak at this level; closing the banner remembers it.

        A new streak, or the same one turning more urgent, gets a new token, so it is shown
        again. A signal gets one per day instead: in a flood only the newest events are read, so the
        start of its streak moves with every event, and each would pop up again.
        """
        start = self.latest.date() if self.signal else self.since
        return self._digest(start.isoformat())

    @property
    def report_token(self) -> str:
        """A short id of what a message about this alert tells; a delivery remembers it.

        For a condition its streak and level (``token``); for a signal its latest event.
        """
        return self._digest(self.latest.isoformat()) if self.signal else self.token

    def _digest(self, moment: str) -> str:
        """Return a short id of this alert at its level and ``moment``."""
        seed = f"{self.key}|{moment}|{self.level.value}"
        return hashlib.sha256(seed.encode()).hexdigest()[:TOKEN_LENGTH]


def _subject(detail: str, key: str) -> str:
    """Return the value of ``key`` in a detail such as ``kind:syslog,destination:3``."""
    if not key:
        return ""
    for part in detail.split(","):
        name, _sep, value = part.partition(":")
        if name == key:
            return value
    return ""


AlertKey = tuple[str, str | None, str | None, str]
"""What tells two alerts apart: action, organisation, group, subject."""


def _streams(
    events: Iterable[AuditEvent], rules: Sequence[AlertRule]
) -> dict[AlertKey, list[AuditEvent]]:
    """Return the events of ``rules`` per key, oldest first; other actions are ignored."""
    by_action = {rule.action: rule for rule in rules}
    streams: dict[AlertKey, list[AuditEvent]] = {}
    for event in sorted(events, key=lambda e: e.at):
        rule = by_action.get(event.action)
        if rule is not None:
            subject = _subject(event.detail, rule.subject)
            key = (event.action, event.organisation, event.group, subject)
            streams.setdefault(key, []).append(event)
    return streams


def _opened(key: AlertKey, since: datetime, last: AuditEvent, *, signal: bool = False) -> Alert:
    """Return the open alert of ``key`` that started at ``since`` and was last seen in ``last``."""
    action, organisation, group, subject = key
    return Alert(
        action,
        RULES_BY_ACTION[action].level_of(last.reason),
        last.reason,
        organisation,
        group,
        subject,
        since,
        last.at,
        last.detail,
        last.trace_id,
        signal,
    )


def condition_alerts(events: Iterable[AuditEvent]) -> list[Alert]:
    """Return the open conditions among ``events``, most urgent and newest first.

    Events of other actions are ignored. Per key the events are read oldest first: a success
    ends the streak, a failure starts one or continues it. Retries and skips change nothing.
    """
    alerts = []
    for key, stream in _streams(events, ALERT_RULES).items():
        since: datetime | None = None
        last: AuditEvent | None = None
        for event in stream:
            if event.outcome is Outcome.SUCCESS:
                since, last = None, None
            elif event.outcome is Outcome.FAILURE:
                since = since or event.at
                last = event
        if since is not None and last is not None:
            alerts.append(_opened(key, since, last))
    return ordered(alerts)


def signal_alerts(
    events: Iterable[AuditEvent],
    now: datetime,
    stays: timedelta,
    held: timedelta = timedelta(),
) -> list[Alert]:
    """Return the open signals among ``events``, most urgent and newest first (ADR 0156).

    A signal is open until ``stays`` passed since its latest event; an event after such a quiet
    period starts a new streak. ``held`` keeps a signal longer without changing its streak: the
    notifier must still find one that waited for the repeat interval.
    """
    alerts = []
    for key, stream in _streams(events, SIGNAL_RULES).items():
        since, last = stream[0].at, stream[0]
        for event in stream[1:]:
            if event.at - last.at >= stays:
                since = event.at
            last = event
        if now - last.at < stays + held:
            alerts.append(_opened(key, since, last, signal=True))
    return ordered(alerts)


def open_alerts(
    events: Iterable[AuditEvent],
    now: datetime,
    stays: timedelta,
    held: timedelta = timedelta(),
) -> list[Alert]:
    """Return every open alert among ``events``: the conditions and the signals.

    ``stays`` and ``held`` are those of ``signal_alerts``.
    """
    found = list(events)
    return ordered([*condition_alerts(found), *signal_alerts(found, now, stays, held)])


def ordered(alerts: Iterable[Alert]) -> list[Alert]:
    """Most urgent first, then the most recently reported."""
    return sorted(alerts, key=lambda a: (-a.level.rank, -a.latest.timestamp(), a.key))


def at_least(alerts: Iterable[Alert], level: AlertLevel | None) -> list[Alert]:
    """Keep the alerts of ``level`` or more urgent; ``None`` keeps nothing."""
    if level is None:
        return []
    return [a for a in alerts if a.level.rank >= level.rank]


def banner_alerts(alerts: Iterable[Alert], dismissed: Iterable[str]) -> list[Alert]:
    """Return the outages the banner shows: every open one not closed for its streak."""
    closed = set(dismissed)
    return [a for a in alerts if a.level is AlertLevel.OUTAGE and a.token not in closed]


def remember_dismissal(dismissed: Sequence[str], token: str) -> list[str]:
    """Add ``token`` to the closed banner alerts, keeping at most ``MAX_DISMISSED``."""
    kept = [t for t in dismissed if t != token]
    return [*kept, token][-MAX_DISMISSED:]


def worker_alert(beat: datetime | None, now: datetime, max_age: timedelta) -> Alert | None:
    """Return the outage of a worker whose heartbeat is older than ``max_age``.

    No heartbeat at all is not an alert: a fresh installation, or a host without a shared
    volume, shows that as *unknown* on System status instead.
    """
    if beat is None or is_fresh(beat, now, max_age):
        return None
    return Alert(WORKER_ALERT, AlertLevel.OUTAGE, WORKER_STALE, None, None, "", beat, beat)


def _visible(principal: Principal, rule: AlertRule) -> Scope | None:
    """Return the scope in which ``principal`` sees ``rule``'s alerts, or ``None`` for none."""
    if LEVELS[rule.permission] is Level.GLOBAL:
        allowed = decide(principal, rule.permission, Target.everything()).allowed
        return Scope(everything=True) if allowed else None
    scope = scope_for(principal, rule.permission)
    return None if scope.is_empty else scope


class AlertService:
    """Reads the open alerts in an admin's reach.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        heartbeat: Returns the worker's last heartbeat, or ``None`` when unknown.
        heartbeat_max_age: Returns how old the heartbeat may be before the worker counts as down.
        signal_open: Returns how long a signal stays open after its latest event
            (``signal_open_hours``).
        depth: Returns how many of the newest events per action are read
            (``alert_events_read``).
    """

    def __init__(  # noqa: PLR0913
        self,
        uow: UnitOfWork,
        clock: Clock,
        heartbeat: Callable[[], datetime | None],
        heartbeat_max_age: Callable[[], timedelta],
        signal_open: Callable[[], timedelta],
        depth: Callable[[], int],
    ) -> None:
        """Store the collaborators."""
        self._depth = depth
        self._uow = uow
        self._clock = clock
        self._heartbeat = heartbeat
        self._max_age = heartbeat_max_age
        self._signal_open = signal_open

    async def open(self, principal: Principal) -> list[Alert]:
        """Return the open alerts ``principal`` may see, most urgent and newest first.

        A platform event is global, so the scope of the audit log already keeps it from anyone
        but a reader with everything in reach; a group-level rule follows the event's group.
        """
        events: list[AuditEvent] = []
        async with self._uow.read() as tx:
            for rule in RULES_BY_ACTION.values():
                scope = _visible(principal, rule)
                if scope is None:
                    continue
                narrow = AuditFilter(source=Source.SYSTEM, action=rule.action)
                entries = await tx.list_audit_events(
                    scope, _depth(rule.action, self._depth()), narrow
                )
                events.extend(entry.event for entry in entries)
        now = self._clock.now()
        alerts = open_alerts(events, now, self._signal_open())
        if _visible(principal, WORKER_RULE) is not None:
            stale = worker_alert(self._heartbeat(), now, self._max_age())
            alerts = ordered([*alerts, stale]) if stale else alerts
        return alerts


def _depth(action: str, depth: int) -> int:
    """Return how many events of ``action`` are read: more where each one is its own alert.

    Many changes in one organisation must not push another's signal out of the reading.
    """
    rule = RULES_BY_ACTION.get(action)
    return max(depth, WITNESS_DEPTH) if rule is not None and rule.any_level else depth


async def condition_events(tx: Transaction, actions: Iterable[str], depth: int) -> list[AuditEvent]:
    """Return the newest events of each condition action, in every scope (a system reader)."""
    events: list[AuditEvent] = []
    for action in actions:
        entries = await tx.list_audit_events(
            Scope(everything=True),
            _depth(action, depth),
            AuditFilter(source=Source.SYSTEM, action=action),
        )
        events.extend(entry.event for entry in entries)
    return events


async def mail_targets(tx: Transaction, organisation_id: int | None) -> list[AlertTarget]:
    """Return who gets alerts through this mail server: an organisation's or the platform's.

    The platform's server also carries the alerts of an organisation without its own.
    """
    if organisation_id is not None:
        found = await tx.alert_targets_of(organisation_id)
        return [t for t in found if t.kind is AlertChannelKind.EMAIL]
    travels: dict[int | None, bool] = {None: True}
    targets = []
    for target in await tx.all_alert_targets():
        owner = target.organisation_id
        if owner is not None and owner not in travels:
            channels = {s.channel for s in await tx.get_channel_settings(owner)}
            travels[owner] = ChannelKind.EMAIL not in channels
        if target.kind is AlertChannelKind.EMAIL and travels[owner]:
            targets.append(target)
    return targets


def reports_since(events: Iterable[AuditEvent], alert: Alert, since: datetime) -> int:
    """Return how many events reported ``alert`` after ``since``.

    A condition is reported by its failures; a signal by every event of its action.
    """
    rule = RULES_BY_ACTION.get(alert.action)
    subject = rule.subject if rule else ""
    return sum(
        1
        for e in events
        if e.action == alert.action
        and e.organisation == alert.organisation
        and e.group == alert.group
        and _subject(e.detail, subject) == alert.subject
        and (e.outcome is Outcome.FAILURE or alert.signal)
        and e.at > since
    )


async def open_conditions(uow: UnitOfWork, action: str) -> list[Alert]:
    """Return every open alert of one condition event, for a watch that starts.

    A watch remembers the conditions it reported in memory; after a restart it reads them
    here, so a condition that ended while the process was down is closed with a success. It
    reads as deep as ``alert_events_read`` can be set, so it never knows less than the portal.
    """
    spec = lookup("alert_events_read")
    depth = int(spec.maximum) if spec and spec.maximum else 0
    async with uow.read() as tx:
        return condition_alerts(await condition_events(tx, (action,), depth))
