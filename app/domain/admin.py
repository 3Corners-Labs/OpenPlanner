"""Admin use cases: authorise, audit and list, all through the matrix (ADR 0014).

Routes never decide on their own: they ask ``authorize`` and show what ``groups`` or
``audit_log`` return. Both the decision and the listing come from the same matrix, so they
cannot disagree.

    authorize(principal, permission, target)
        ├─ GROUP level: look up the group and its organisation (unknown → group_not_found)
        ├─ decide() ──► allowed  ──► return
        └─────────────► denied   ──► audit event (denied, reason) ──► return

    authorize_group(principal, permission, slug) -> GroupSummary
        └─ the same, then ``require``: the group comes back without an Optional, for a use
           case that also needs to show it (a write re-reads it in its own locked transaction)

Logins and logouts are recorded once per organisation and group the admin holds a grant on
(their ``Membership``s), so an organisation admin sees the logins of the admins of their own
organisation; without such a context (superuser, no role) the event is global and only the
superuser sees it. Each login also refreshes the admin's staff record, with the entitlement
values that were refused (ADR 0049), and audits what changed in their roles and memberships
since the last one (ADR 0046).
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from app.domain.activity_alert import COUNTED_ACTIONS, ActivityAlert, alert_for
from app.domain.audit import ANONYMOUS_ACTOR, AuditEntry, AuditEvent, AuditFilter, Outcome
from app.domain.audit_export import EXPORT_EVENT, audit_csv
from app.domain.authorization import (
    LEVELS,
    MATRIX,
    ApiScope,
    Decision,
    Level,
    Permission,
    Principal,
    Reach,
    Reason,
    Role,
    Scope,
    Target,
    decide,
    granting_role,
    holds_a_role,
    reaches,
    role_keys,
    scope_for,
)
from app.domain.csv_export import ExportLimits, ExportRefusal, ExportRefused, export_window
from app.domain.entitlements import Refusal
from app.domain.errors import DomainError, ErrorCode
from app.domain.event_schema import Envelope, to_record
from app.domain.lookups import group_summary_by_slug
from app.domain.ports import Clock, Transaction, UnitOfWork
from app.domain.retention import RetentionOverview, candidates_before, summarise
from app.domain.retention_limits import RetentionLimitsOf, default_retention_limits
from app.domain.scheduling import GroupSummary
from app.domain.staff import (
    EXPORTED_EVENT,
    Membership,
    RefusedEntitlement,
    StaffFilter,
    StaffMember,
    StaffStatus,
    change_events,
)
from app.domain.tasks import ActiveJobs
from app.domain.tunable import value_of

ANONYMOUS = ANONYMOUS_ACTOR
"""Actor recorded for events without a logged-in admin (e.g. a failed login)."""

LOGIN_EVENT = "admin.login"
LOGOUT_EVENT = "admin.logout"
ENTITLEMENT_REFUSED_EVENT = "auth.entitlement_refused"
"""ADR 0049 point 7: a login carried entitlement values this installation does not recognise."""
ENTITLEMENT_MISMATCH_EVENT = "auth.entitlement_mismatch"
"""ADR 0049 point 13: in shadow mode the entitlement claim disagrees with the legacy claims."""
AMBIGUOUS_CLAIMS_EVENT = "auth.ambiguous_claims"
"""ADR 0049 point 14: a login refused because its legacy claims were ambiguous."""


READ_WHEN_ARCHIVED: frozenset[Permission] = MATRIX[Role.AUDITOR] | {Permission.BOOKINGS_VIEW}
"""ADR 0084 point 3: what stays possible on an archived group: the read-only permissions of
the compliance role, and the bookings (the past ones, until the purge job has removed them)."""


@dataclass(frozen=True)
class Authorization:
    """The outcome of ``AdminService.authorize``: decision, target and the group, if any."""

    decision: Decision
    target: Target
    group: GroupSummary | None = None


AUDIT_LOG_LIMIT = 100
"""How many of the newest events the audit page lists; the export reads more (ADR 0040)."""


async def _staff_in_scope(tx: Transaction, scope: Scope, narrow: StaffFilter) -> list[StaffMember]:
    """Return the staff of ``narrow`` ``scope`` may see, each with only the memberships in scope."""
    return [m.within(scope) for m in await tx.list_staff(scope, narrow)]


class AdminService:
    """Application service for the admin portal.

    Args:
        uow: Opens database transactions.
        clock: Current time, for audit events.
        retention_of: The organisation's maximum for bookings on hold, for the retention
            overview (ADR 0102, class D).
        alert_thresholds: Per hourly alert (``app.domain.activity_alert``), its threshold or
            the live setting that holds it: ``planner_changes_alert_per_hour`` for
            ``CHANGES_ALERT`` and ``contact_reveals_alert_per_hour`` for ``REVEALS_ALERT``
            (class C). Without one, ``record_change`` refuses the permission that alert counts.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        retention_of: RetentionLimitsOf = default_retention_limits,
        alert_thresholds: Mapping[ActivityAlert, int | Callable[[], int]] | None = None,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._retention_of = retention_of
        self._alert_thresholds = dict(alert_thresholds or {})

    async def record_change(
        self,
        tx: Transaction,
        at: datetime,
        principal: Principal,
        permission: Permission,
        organisation: str | None,
        group: str | None,
        detail: str = "",
        *,
        booking_id: int | None = None,
    ) -> None:
        """Record a successful admin action and run the hourly alert that counts it, if any.

        The same event as the module's ``record_change``, in the caller's transaction. For a
        permission that an alert counts (``app.domain.activity_alert``), the alert is checked
        right after the event with this service's threshold.

        Raises:
            ValueError: If an alert counts ``permission`` and this service has no threshold
                for it; the caller's transaction then rolls back with the event.
        """
        event = _change_event(at, principal, permission, organisation, group, detail, booking_id)
        await tx.add_audit_event(event)
        alert = alert_for(permission)
        if alert is not None:
            threshold = self._alert_thresholds.get(alert)
            if threshold is None:
                raise ValueError(f"{alert.action} counts {permission.value}: no threshold given")
            await alert.check(tx, event, value_of(threshold))

    async def authorize(
        self,
        principal: Principal,
        permission: Permission,
        *,
        group_slug: str | None = None,
        organisation_slug: str | None = None,
    ) -> Authorization:
        """Decide whether ``principal`` may use ``permission``; audit every denial.

        An archived group (ADR 0084) is read-only: every permission outside
        ``READ_WHEN_ARCHIVED`` is refused on it, whatever the matrix says, so no use case
        needs its own check.

        Raises:
            DomainError: ``group_not_found`` for an unknown group, ``group_archived`` for a
                change to an archived group.
            ValueError: If the target needed by the permission's level is missing.
        """
        group: GroupSummary | None = None
        if LEVELS[permission] is not Level.GLOBAL and group_slug is not None:
            group = await self._load_group(permission, group_slug)
        return await self._decide(principal, permission, group, organisation_slug)

    async def scoped(self, principal: Principal, permission: Permission, slug: str) -> Scope:
        """Authorise an organisation-level ``permission`` on ``slug`` and return its ``Scope``.

        ``authorize`` and ``require`` in one, for a use case that then queries with the scope the
        matrix gives: the one way an organisation-level use case starts.

        Raises:
            DomainError: ``not_permitted`` (audited).
        """
        require(await self.authorize(principal, permission, organisation_slug=slug))
        return scope_for(principal, permission)

    async def authorize_group(
        self, principal: Principal, permission: Permission, slug: str
    ) -> GroupSummary:
        """Authorise ``permission`` on the group ``slug`` and return the group.

        ``authorize`` and ``require`` in one: the group comes from the same read that decided,
        so a use case that only needs to see it does not read it again. A use case that
        changes the group still re-reads it inside its own locked transaction.

        Raises:
            DomainError: ``group_not_found``, ``group_archived`` for a change to an archived
                group, or ``not_permitted`` (audited).
            ValueError: If ``permission`` is global and so has no group.
        """
        if LEVELS[permission] is Level.GLOBAL:
            raise ValueError(f"{permission} needs a group")
        group = await self._load_group(permission, slug)
        require(await self._decide(principal, permission, group, None))
        return group

    async def _load_group(self, permission: Permission, slug: str) -> GroupSummary:
        """Return group ``slug``; an archived group refuses what is not read-only (ADR 0084).

        Raises:
            DomainError: ``group_not_found`` or ``group_archived``.
        """
        async with self._uow.read() as tx:
            group = await group_summary_by_slug(tx, slug)
        if group.group.is_archived and permission not in READ_WHEN_ARCHIVED:
            raise DomainError(ErrorCode.GROUP_ARCHIVED)
        return group

    async def _decide(
        self,
        principal: Principal,
        permission: Permission,
        group: GroupSummary | None,
        organisation_slug: str | None,
    ) -> Authorization:
        """Decide on the target ``permission``'s level asks for and audit a denial.

        Raises:
            ValueError: If that target is missing.
        """
        level = LEVELS[permission]
        if level is Level.GROUP:
            if group is None:
                raise ValueError(f"{permission} needs a group")
            target = Target.for_group(group.group.slug, group.organisation_slug)
        elif level is Level.ORGANISATION:
            # An organisation-level permission on a group's page: the group's organisation.
            if group is not None:
                organisation_slug = group.organisation_slug
            if organisation_slug is None:
                raise ValueError(f"{permission} needs an organisation")
            target = Target.for_organisation(organisation_slug)
        else:
            target = Target.everything()
        decision = decide(principal, permission, target)
        if not decision.allowed:
            await self.record(
                principal.subject,
                permission.value,
                Outcome.DENIED,
                decision.reason.value,
                target.organisation,
                target.group,
            )
        return Authorization(decision, target, group)

    async def authorize_anywhere(
        self, principal: Principal, permission: Permission
    ) -> Authorization:
        """Decide whether ``principal`` may use ``permission`` on at least one target.

        For overview pages of organisation- or group-level permissions (for example the audit
        log of every organisation in scope); the page then lists only what the scope covers.
        Global permissions are delegated to ``authorize``. A denial is audited.
        """
        if LEVELS[permission] is Level.GLOBAL:
            return await self.authorize(principal, permission)
        if scope_for(principal, permission).is_empty:
            reason = Reason.OUT_OF_SCOPE if holds_a_role(principal) else Reason.NO_ROLE
            await self.record(principal.subject, permission.value, Outcome.DENIED, reason.value)
            return Authorization(Decision(False, reason), Target.everything())
        role = granting_role(principal, permission)
        return Authorization(Decision(True, Reason.ROLE, role), Target.everything())

    async def authorize_organisation(
        self, principal: Principal, permission: Permission, slug: str
    ) -> int:
        """Authorise ``permission`` on the organisation ``slug`` and return its id.

        Raises:
            DomainError: ``not_permitted`` (audited) or ``organisation_not_found``.
        """
        require(await self.authorize(principal, permission, organisation_slug=slug))
        organisation_id = await self.organisation_id(slug)
        if organisation_id is None:
            raise DomainError(ErrorCode.ORGANISATION_NOT_FOUND)
        return organisation_id

    async def organisation_id(self, slug: str) -> int | None:
        """Return the id of the organisation ``slug``, or ``None`` when there is none.

        A request on an organisation shows that organisation's own words (ADR 0077).
        """
        async with self._uow.read() as tx:
            found = await tx.get_organisation(slug)
        return found.id if found is not None else None

    async def home_organisation(self, principal: Principal) -> str | None:
        """Return the one organisation ``principal`` belongs to, or ``None`` (ADR 0042 step 5).

        Its class D settings (time format, time zone) then apply on the admin's pages. The
        superuser, and an admin of more than one organisation, follow the platform values.
        """
        if Reach.EVERYTHING in reaches(principal):
            return None
        slugs = {g.organisation for g in principal.grants if g.organisation is not None}
        return next(iter(slugs)) if len(slugs) == 1 else None

    async def record(
        self,
        actor: str,
        action: str,
        outcome: Outcome,
        reason: str = "",
        organisation: str | None = None,
        group: str | None = None,
        detail: str = "",
    ) -> None:
        """Write an audit event (logins, denials, changes).

        Raises:
            ValueError: For a success that an hourly alert counts: ``record_change`` writes
                those, with their alert (``app.domain.activity_alert``).
        """
        if outcome is Outcome.SUCCESS and action in COUNTED_ACTIONS:
            raise ValueError(f"a success of {action} is counted: use record_change")
        event = AuditEvent(
            self._clock.now(), actor, action, outcome, reason, organisation, group, detail
        )
        async with self._uow.locked() as tx:
            await tx.add_audit_event(event)

    async def record_login(
        self,
        principal: Principal,
        refused: Sequence[Refusal] = (),
        mismatch: str | None = None,
        email: str | None = None,
    ) -> None:
        """Audit a login and refresh the admin's staff record, in one transaction (ADR 0046).

        ``email`` is the verified address of this login (ADR 0117 step 10b); it replaces the
        stored one, and without it the stored one is cleared, so a stale address never stays.
        It goes into the staff record only: never into an audit event, a log line or a job.

        ``refused`` entitlement values are kept on the record and audited once per
        organisation they name (global for values naming none), with the values and reason
        codes as detail (ADR 0049 point 7). A shadow-mode ``mismatch`` is audited as well.
        """
        now = self._clock.now()
        memberships = memberships_of(principal)
        async with self._uow.locked() as tx:
            await self._record_session_event(tx, principal, LOGIN_EVENT, memberships)
            old = await tx.get_staff(principal.subject)
            if old is not None and old.status is StaffStatus.ERASED:
                old = None  # an erased person who returns starts a fresh record (ADR 0046)
            new = StaffMember(
                subject=principal.subject,
                display_name=principal.display_name,
                roles=principal.roles,
                memberships=frozenset(memberships),
                first_seen_at=old.first_seen_at if old else now,
                last_login_at=now,
                last_seen_at=now,
                last_logout_at=old.last_logout_at if old else None,
                email=email,
                email_at=now if email else None,
                screen_name=old.screen_name if old else None,  # a login never loses the name
                refused=tuple(
                    RefusedEntitlement(r.value, r.reason.value, r.organisation, now)
                    for r in refused
                ),
            )
            for event in change_events(old, new):
                await tx.add_audit_event(event)
            for event in refusal_events(principal.subject, now, refused):
                await tx.add_audit_event(event)
            if mismatch is not None:
                await tx.add_audit_event(
                    AuditEvent(
                        now,
                        principal.subject,
                        ENTITLEMENT_MISMATCH_EVENT,
                        Outcome.FAILURE,
                        "",
                        None,
                        None,
                        mismatch,
                    )
                )
            await tx.save_staff(new)

    async def record_refused_login(self, subject: str, reason: str) -> None:
        """Audit a refused login (``ambiguous_claims`` or ``too_many_entitlements``)."""
        await self.record(subject, AMBIGUOUS_CLAIMS_EVENT, Outcome.DENIED, reason)

    async def record_logout(self, principal: Principal) -> None:
        """Audit a logout and note it on the admin's staff record."""
        memberships = memberships_of(principal)
        async with self._uow.locked() as tx:
            await self._record_session_event(tx, principal, LOGOUT_EVENT, memberships)
            await tx.set_staff_logout(principal.subject, self._clock.now())

    async def record_seen(self, principal: Principal) -> None:
        """Note that the admin is active now (the caller throttles how often)."""
        async with self._uow.locked() as tx:
            await tx.set_staff_seen(principal.subject, self._clock.now())

    async def _record_session_event(
        self, tx: Transaction, principal: Principal, action: str, memberships: list[Membership]
    ) -> None:
        """Write ``action`` once per membership of ``principal`` (global without any)."""
        roles = ",".join(role_keys(principal))
        now = self._clock.now()
        contexts: list[tuple[str | None, str | None]] = [
            (m.organisation, m.group) for m in memberships
        ]
        for organisation, group in contexts or [(None, None)]:
            event = AuditEvent(
                now, principal.subject, action, Outcome.SUCCESS, roles, organisation, group
            )
            await tx.add_audit_event(event)

    async def staff(
        self, principal: Principal, narrow: StaffFilter | None = None
    ) -> list[StaffMember]:
        """Return the staff ``principal`` may see, each with only the memberships in scope."""
        scope = scope_for(principal, Permission.STAFF_VIEW)
        async with self._uow.read() as tx:
            return await _staff_in_scope(tx, scope, narrow or StaffFilter())

    async def staff_providers(self, principal: Principal) -> frozenset[str]:
        """Return the providers the people in ``principal``'s scope signed in through."""
        return frozenset(m.provider for m in await self.staff(principal))

    async def export_staff(
        self, principal: Principal, narrow: StaffFilter, limits: ExportLimits
    ) -> list[StaffMember]:
        """Return the people of exactly ``narrow`` inside the viewer's scope, for the CSV.

        The same scope and filter as the list (``staff.view``); every export, and every refused
        one, is an audit event (``staff.exported``, detail ``rows:<n>`` of people), at the
        organisation when the viewer's scope or the filter names exactly one (ADR 0046 point 6).

        Raises:
            ExportRefused: ``too_many_rows``; narrow the filter.
        """
        scope = scope_for(principal, Permission.STAFF_VIEW)
        fitting: list[StaffMember] | None = None
        async with self._uow.read() as tx:  # one snapshot: the count and the people agree
            if await tx.count_staff(scope, narrow) <= limits.max_rows:  # a person is a row at least
                members = await _staff_in_scope(tx, scope, narrow)
                if sum(len(m.grants()) for m in members) <= limits.max_rows:  # one row per grant
                    fitting = members
        if fitting is None:
            await self._record_staff_export(principal, scope, narrow, Outcome.FAILURE, 0)
            raise ExportRefused(ExportRefusal.TOO_MANY_ROWS)
        await self._record_staff_export(principal, scope, narrow, Outcome.SUCCESS, len(fitting))
        return fitting

    async def _record_staff_export(
        self, principal: Principal, scope: Scope, narrow: StaffFilter, outcome: Outcome, rows: int
    ) -> None:
        """Audit a staff export at the one organisation it covers, else at the platform."""
        single = next(iter(scope.organisations)) if len(scope.organisations) == 1 else None
        organisation = narrow.organisation or (None if scope.everything else single)
        async with self._uow.locked() as tx:
            await tx.add_audit_event(
                AuditEvent(
                    self._clock.now(),
                    principal.subject,
                    EXPORTED_EVENT,
                    outcome,
                    ExportRefusal.TOO_MANY_ROWS if outcome is Outcome.FAILURE else "",
                    organisation,
                    detail=f"rows:{rows}" if outcome is Outcome.SUCCESS else "",
                )
            )

    async def staff_member(self, principal: Principal, member_id: int) -> StaffMember | None:
        """Return one person if ``principal`` may see them, else ``None`` (as if unknown)."""
        found = await self.staff(principal, StaffFilter(id=member_id))
        return found[0] if found else None

    async def own_refusals(self, principal: Principal) -> tuple[RefusedEntitlement, ...]:
        """Return the entitlement values of the admin's own last login that were refused.

        For the *My rights* page (ADR 0049 point 8): one's own record, no scope involved.
        """
        async with self._uow.read() as tx:
            member = await tx.get_staff(principal.subject)
        return member.refused if member else ()

    async def groups(
        self,
        principal: Principal,
        permission: Permission = Permission.GROUP_VIEW,
        *,
        archived: bool = False,
    ) -> list[GroupSummary]:
        """Return the groups ``principal`` may use ``permission`` on (database-side scope).

        The groups in use, or with ``archived`` the archived ones (ADR 0084).
        """
        async with self._uow.read() as tx:
            return await tx.list_groups(scope_for(principal, permission), archived=archived)

    async def organisation_name(self, slug: str) -> str:
        """Return the name of organisation ``slug`` for a page header, or the slug if unknown.

        The route that calls this has already authorised the organisation (ADR 0014); the
        name is what the admin sees in the header and breadcrumbs (ADR 0047 step 3).
        """
        async with self._uow.read() as tx:
            found = await tx.get_organisation(slug)
        return found.name if found else slug

    async def active_jobs(self, limit: int) -> ActiveJobs:
        """Return the running and failed background jobs for the overview (ADR 0061 §2).

        Platform-wide: the widget's route carries ``dashboard.view``, a global permission,
        and a job is shown by type, state and moment only, never by its booking.
        """
        async with self._uow.read() as tx:
            return await tx.active_jobs(limit)

    async def audit_log(
        self, principal: Principal, narrow: AuditFilter | None = None, limit: int = AUDIT_LOG_LIMIT
    ) -> list[AuditEntry]:
        """Return the newest audit events ``principal`` may see, with the actors' names.

        The scope is exact per level (ADR 0031): a group admin sees their groups' events, an
        organisation admin also the organisation's own, the superuser also global ones.
        ``narrow`` filters within that scope and never widens it.
        """
        scope = scope_for(principal, Permission.AUDIT_VIEW)
        async with self._uow.read() as tx:
            return await tx.list_audit_events(scope, limit, narrow)

    async def export_audit(
        self,
        principal: Principal,
        narrow: AuditFilter,
        envelope: Envelope,
        limits: ExportLimits,
    ) -> tuple[str, int]:
        """Return the CSV of exactly ``narrow`` inside the principal's scope, and its row count.

        Without a period the last ``limits.max_days`` are exported. Every export, and every
        refused one, is itself an audit event (``audit.export``, detail ``rows:<n>``) at the
        level of what was exported (ADR 0040, part 3).

        Raises:
            ExportRefused: ``too_many_days`` or ``too_many_rows``; narrow the filter.
        """
        scope = scope_for(principal, Permission.AUDIT_EXPORT)
        try:
            since, until = export_window(narrow.since, narrow.until, self._clock.now(), limits)
            async with self._uow.read() as tx:
                entries = await tx.list_audit_events(
                    scope, limits.max_rows + 1, replace(narrow, since=since, until=until)
                )
            if len(entries) > limits.max_rows:
                raise ExportRefused(ExportRefusal.TOO_MANY_ROWS)
        except ExportRefused as refused:
            await self._record_export(principal, scope, narrow, Outcome.FAILURE, refused.code)
            raise
        await self._record_export(principal, scope, narrow, Outcome.SUCCESS, "", len(entries))
        return audit_csv(to_record(entry.event, envelope) for entry in entries), len(entries)

    async def _record_export(
        self,
        principal: Principal,
        scope: Scope,
        narrow: AuditFilter,
        outcome: Outcome,
        reason: str,
        rows: int = 0,
    ) -> None:
        """Audit an export at the narrowest level that covers it."""
        async with self._uow.locked() as tx:
            summary = await tx.get_group_summary(narrow.group) if narrow.group else None
            if summary is not None:
                organisation, group = summary.organisation_slug, summary.group.slug
            elif not scope.everything and len(scope.organisations) == 1 and not scope.groups:
                organisation, group = next(iter(scope.organisations)), None
            else:
                organisation, group = None, None
            await tx.add_audit_event(
                AuditEvent(
                    self._clock.now(),
                    principal.subject,
                    EXPORT_EVENT,
                    outcome,
                    reason,
                    organisation,
                    group,
                    f"rows:{rows}" if outcome is Outcome.SUCCESS else "",
                )
            )

    async def retention(self, principal: Principal) -> RetentionOverview:
        """Return whether personal data is removed on time, per group in scope (ADR 0039)."""
        now = self._clock.now()
        scope = scope_for(principal, Permission.RETENTION_VIEW)
        async with self._uow.read() as tx:
            facts = await tx.list_retention(scope, candidates_before(now))
            shown = {g.group.group.id for g in facts.groups if g.group.group.id is not None}
            records = await tx.requests_holding_data(shown)
        return summarise(facts, now, self._retention_of, records)


def memberships_of(principal: Principal) -> list[Membership]:
    """Return one membership per grant on an organisation or group, in a stable order.

    The superuser's grant names no target and is no membership; its role is on the record.
    """
    found = [
        Membership(g.role, g.organisation, g.group)
        for g in principal.grants
        if g.organisation is not None
    ]
    return sorted(found, key=lambda m: m.sort_key)


def refusal_events(subject: str, now: datetime, refused: Sequence[Refusal]) -> list[AuditEvent]:
    """Return one ``auth.entitlement_refused`` event per organisation named (ADR 0049 point 7).

    Values naming no known organisation go into one global event, which only the superuser
    sees. The detail lists ``reason:value`` parts (``unknown_organisation:fin-x``, ADR 0103
    point 6); values hold prefixes, role keys and IdP values, never personal data. A detail that
    would not fit is counted instead.
    """
    by_organisation: dict[str | None, list[Refusal]] = {}
    for refusal in refused:
        by_organisation.setdefault(refusal.organisation, []).append(refusal)
    events = []
    for organisation, found in sorted(by_organisation.items(), key=lambda item: item[0] or ""):
        detail = ",".join(f"{r.reason.value}:{r.value}" for r in found)
        if len(detail) > 255:
            detail = f"refused:{len(found)}"
        events.append(
            AuditEvent(
                now,
                subject,
                ENTITLEMENT_REFUSED_EVENT,
                Outcome.FAILURE,
                "",
                organisation,
                None,
                detail,
            )
        )
    return events


def require(authorization: Authorization) -> Authorization:
    """Raise ``not_permitted`` unless the matrix allowed it (the denial is already audited).

    Use cases call this after ``AdminService.authorize``, so the route's check is never the
    only line of defence.
    """
    if not authorization.decision.allowed:
        raise DomainError(ErrorCode.NOT_PERMITTED)
    return authorization


async def record_change(
    tx: Transaction,
    at: datetime,
    principal: Principal,
    permission: Permission,
    organisation: str | None,
    group: str | None,
    detail: str = "",
    *,
    booking_id: int | None = None,
) -> None:
    """Record a successful admin action in the same transaction as the action itself.

    Mostly a change; also a request worth accounting for, such as showing a participant's
    contact details (ADR 0044 §2). ``detail`` names what changed or was asked for (field
    names, ``rule.add``-style keys), never values; ``booking_id`` names the booking it is about.
    A permission that an hourly alert counts goes through ``AdminService.record_change``, which
    runs the alert as well.

    Raises:
        ValueError: If an hourly alert counts ``permission`` (``app.domain.activity_alert``).
    """
    alert = alert_for(permission)
    if alert is not None:
        raise ValueError(f"{alert.action} counts {permission.value}: use AdminService")
    event = _change_event(at, principal, permission, organisation, group, detail, booking_id)
    await tx.add_audit_event(event)


async def record_client_action(
    tx: Transaction,
    at: datetime,
    client_id: str,
    api_scope: ApiScope,
    organisation: str | None,
    detail: str = "",
    *,
    refused: ErrorCode | None = None,
) -> None:
    """Record what an API client did to an organisation, or the ``refused`` attempt.

    The machine's counterpart of ``record_change``: codes in ``detail``, never values.
    """
    await tx.add_audit_event(
        AuditEvent(
            at,
            client_id,
            api_scope.value,
            Outcome.DENIED if refused else Outcome.SUCCESS,
            refused.value if refused else "",
            organisation,
            detail=detail,
        )
    )


def _change_event(
    at: datetime,
    principal: Principal,
    permission: Permission,
    organisation: str | None,
    group: str | None,
    detail: str,
    booking_id: int | None,
) -> AuditEvent:
    """Build the audit event of a successful admin action (field names, never values)."""
    return AuditEvent(
        at,
        principal.subject,
        permission.value,
        Outcome.SUCCESS,
        "",
        organisation,
        group,
        detail,
        booking_id=booking_id,
    )
