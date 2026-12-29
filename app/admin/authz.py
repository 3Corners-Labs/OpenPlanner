"""The one way into admin routes: ``RequirePermission`` (ADR 0014).

Every admin route depends on exactly one ``RequirePermission``. It resolves the logged-in
principal, asks ``AdminService.authorize`` (which audits denials), logs the decision and either
returns an ``AdminContext`` or raises ``LoginRequired`` / ``AccessDenied``. The dependency
object is inspectable, so a test can prove that no admin route lacks one.

Templates receive ``can(permission, group=None)`` to show only the actions the matrix allows;
hiding is a convenience, the server always decides again.

The principal is resolved once per request by ``load_principal`` (a dependency of every admin
router): the session cookie gives the login's claims, the ``LoginService`` resolves them with
the directory and the role catalogue into grants (ADR 0049), so a renamed or deleted
organisation or group, or a changed custom role, takes effect on the next request without a
new login.

A heavy change (``proof``, ADR 0162 point 5) also needs a login the person really made:
``ProvenLoginRequired`` sends them to the provider and back to the page they were on.

During maintenance (ADR 0038) every request that is not a GET also passes
``decide_in_maintenance``: only the permissions in ``MAINTENANCE_WRITABLE`` and routes declared
``maintenance_safe`` go ahead, and only for the superuser. A refusal is logged, audited as
``maintenance.refused`` and raised as ``MaintenanceRefused`` (a 503 page).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Annotated
from urllib.parse import quote

import structlog
from fastapi import Depends, Request

from app.admin.return_to import return_path
from app.admin.session import (
    current_login,
    current_session,
    load_login,
    login_age,
    reject_session,
)
from app.domain.admin import AdminService, Authorization
from app.domain.admin_session_service import AdminSessionService
from app.domain.admin_sessions import SessionPolicy
from app.domain.authorization import (
    LEVELS,
    Level,
    Permission,
    Principal,
    Role,
    Target,
    decide,
    decide_in_maintenance,
    scope_for,
    target_text,
)
from app.domain.capacity_service import CapacityService
from app.domain.event_context import bind_actor_role, bind_level
from app.domain.flow_service import FlowService
from app.domain.login_service import LoginService
from app.domain.maintenance_service import MaintenanceService
from app.domain.overview_layout import OverviewLayoutService
from app.domain.pool_planning import PoolPlanningService
from app.domain.ports import Clock
from app.domain.roles import RoleService
from app.domain.scheduling import GroupSummary
from app.domain.skill_service import SkillService
from app.domain.staff_screen_names import StaffScreenNames
from app.domain.tenant_context import TenantContext, narrow_tenant
from app.web.locale import RequestLocale, request_locale
from app.web.organisation_settings import follow

log = structlog.get_logger()


class LoginRequired(Exception):  # noqa: N818 - control flow, rendered as a redirect
    """No (valid) admin session; the visitor is sent to the login."""


class AccessDenied(Exception):  # noqa: N818 - control flow, rendered as a 403 page
    """The matrix refused the request."""


class MaintenanceRefused(Exception):  # noqa: N818 - control flow, rendered as a 503 page
    """Maintenance is on and this change is not one that may go ahead (ADR 0038)."""


READ_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
"""Methods that never change anything; maintenance leaves them alone."""


class ReauthRequired(Exception):  # noqa: N818 - control flow, rendered as a redirect
    """A change needs a recent login; the admin is sent to the IdP and back to ``next_path``.

    Args:
        next_path: The page to return to (a form page, never a POST target).
    """

    def __init__(self, next_path: str) -> None:
        """Store where to return after the fresh login."""
        super().__init__(next_path)
        self.next_path = next_path


class ProvenLoginRequired(Exception):  # noqa: N818 - control flow, the edge starts a login
    """A heavy change needs a login the person really made, not one of single sign-on.

    Args:
        held_back: Whether a change waits for it, so the person must make it again afterwards.
    """

    def __init__(self, *, held_back: bool) -> None:
        """Store whether a change was held back."""
        super().__init__()
        self.held_back = held_back


class Proof(StrEnum):
    """For whom a heavy change asks a real login first (ADR 0162 point 5).

    Attributes:
        EVERYONE: For whoever may make the change.
        SUPERUSER: For a superuser only: the same change by an organisation's administrator can
            never touch a superuser's rights.
    """

    EVERYONE = "everyone"
    SUPERUSER = "superuser"

    def asks(self, principal: Principal) -> bool:
        """Whether ``principal`` needs a real login for the change."""
        return self is Proof.EVERYONE or Role.SUPERUSER in principal.roles


@dataclass(frozen=True)
class AdminContext:
    """What an admin route gets: the principal, the decision and the group, if any."""

    principal: Principal
    authorization: Authorization

    @property
    def group(self) -> GroupSummary:
        """The group of a group-level route."""
        if self.authorization.group is None:  # pragma: no cover - programming error
            raise LookupError("route has no group")
        return self.authorization.group


async def _scope_to_organisation(
    service: AdminService,
    principal: Principal,
    authorization: Authorization,
    locale: RequestLocale,
) -> None:
    """Show the words of the request's organisation on a route that has no group (ADR 0077).

    The organisation is the one in the route, else the only organisation of the person; a
    superuser or an admin of several organisations gets the shipped words.
    """
    slug = authorization.target.organisation or await service.home_organisation(principal)
    if slug is not None:
        organisation_id = await service.organisation_id(slug)
        if organisation_id is not None:
            locale.gettext.scope_to(organisation_id, None)


def admin_service(request: Request) -> AdminService:
    """Return the application's admin service."""
    service: AdminService = request.app.state.admin_service
    return service


def screen_names(request: Request) -> StaffScreenNames:
    """Return the application's screen-name service (ADR 0123 step 5c)."""
    service: StaffScreenNames = request.app.state.staff_names
    return service


def skill_service(request: Request) -> SkillService:
    """Return the application's skill service (ADR 0121)."""
    service: SkillService = request.app.state.skill_service
    return service


def capacity_service(request: Request) -> CapacityService:
    """Return the application's capacity service (ADR 0121)."""
    service: CapacityService = request.app.state.capacity_service
    return service


def pool_planning_service(request: Request) -> PoolPlanningService:
    """Return the application's pool staffing service (ADR 0122)."""
    service: PoolPlanningService = request.app.state.pool_planning_service
    return service


def flow_service(request: Request) -> FlowService:
    """Return the application's flow service (ADR 0121 step 2d)."""
    service: FlowService = request.app.state.flow_service
    return service


def role_service(request: Request) -> RoleService:
    """Return the application's role service (custom roles, ADR 0039)."""
    service: RoleService = request.app.state.role_service
    return service


def login_service(request: Request) -> LoginService:
    """Return the application's login service (claims to grants, ADR 0049)."""
    service: LoginService = request.app.state.login_service
    return service


def maintenance_service(request: Request) -> MaintenanceService:
    """Return the application's maintenance service."""
    service: MaintenanceService = request.app.state.maintenance_service
    return service


def session_service(request: Request) -> AdminSessionService:
    """Return the application's admin session register (ADR 0098)."""
    service: AdminSessionService = request.app.state.admin_session_service
    return service


def session_policy(request: Request) -> SessionPolicy:
    """Return the session settings now in force (class C, so read per request)."""
    settings = request.app.state.settings
    return SessionPolicy(
        lifetime=timedelta(hours=settings.admin_session_hours),
        idle=timedelta(minutes=settings.admin_idle_minutes),
        seen_interval=timedelta(seconds=settings.staff_last_seen_interval_seconds),
        max_sessions=settings.admin_max_sessions_per_person,
    )


async def load_principal(request: Request) -> None:
    """Resolve the logged-in principal with its grants once, for the whole request.

    The session is looked up in the register first (ADR 0098); a reference that is ended,
    idle or past its lifetime gives no principal.
    """
    request.state.admin_activity_written = await load_login(
        request, session_service(request), session_policy(request)
    )
    claims = current_login(request)
    principal = None
    if claims is not None:
        principal = await login_service(request).principal_for(claims)
        if principal is None:
            await reject_session(request, session_service(request))
    if principal is not None:
        # ADR 0042 step 5: the admin's own organisation's time format and zone apply.
        live = getattr(request.app.state, "live_settings", None)
        home = await admin_service(request).home_organisation(principal)
        follow(request, live.organisation_id(home) if live else None)
    request.state.admin_principal = principal


def session_principal(request: Request) -> Principal | None:
    """Return the logged-in principal of ``request``.

    Outside an admin router (where ``load_principal`` did not run) there is none: the
    register is only looked up there, so nothing else may count as logged in.
    """
    loaded: Principal | None | bool = getattr(request.state, "admin_principal", False)
    return loaded if isinstance(loaded, Principal) else None


async def _note_activity(request: Request, principal: Principal) -> None:
    """Write the admin's "last seen" to the staff record when the session's was just written.

    ``last_seen_at`` of the session is written at most once per interval (ADR 0098 point 4);
    the staff record follows it, so both use the one setting.
    """
    if getattr(request.state, "admin_activity_written", False):
        request.state.admin_activity_written = False
        await admin_service(request).record_seen(principal)


def overview_layout_service(request: Request) -> OverviewLayoutService:
    """Return the application's service for the admins' own overview layouts (ADR 0096)."""
    service: OverviewLayoutService = request.app.state.overview_layout_service
    return service


def overview_layout(request: Request) -> tuple[str, ...] | None:
    """Return the signed-in admin's own layout as ``load_top_counts`` read it, or ``None``."""
    stored: tuple[str, ...] | None = getattr(request.state, "overview_layout", None)
    return stored


def can_function(principal: Principal) -> Callable[..., bool]:
    """Return ``can(permission, group=None, organisation=None)`` for templates (same matrix).

    With a group (or an organisation slug) an organisation-level permission is decided on that
    group's organisation, and a group-level one on that group; without an object a permission
    of a lower level asks whether the principal holds it anywhere (a menu entry, a list).
    """

    def can(
        permission: Permission,
        group: GroupSummary | None = None,
        organisation: str | None = None,
    ) -> bool:
        level = LEVELS[permission]
        if level is Level.GLOBAL:
            return decide(principal, permission, Target.everything()).allowed
        if group is not None and level is Level.GROUP:
            target = Target.for_group(group.group.slug, group.organisation_slug)
            return decide(principal, permission, target).allowed
        org = group.organisation_slug if group is not None else organisation
        if org is not None and level is Level.ORGANISATION:
            return decide(principal, permission, Target.for_organisation(org)).allowed
        return not scope_for(principal, permission).is_empty

    return can


class RequirePermission:
    """FastAPI dependency: allow the request only if the matrix grants ``permission``.

    Args:
        permission: The one permission this route needs.
        group_param: Name of the path parameter with the group slug (group-level routes).
        organisation_param: Name of the path parameter with the organisation slug
            (organisation-level routes). Without either, a non-global permission must be
            held for at least one target.
        fresh: For changes and their forms: the login may be at most
            ``ADMIN_REAUTH_MINUTES`` old, so revoked roles stop working within that time.
        proof: For a heavy change (ADR 0162 point 5): who must really have logged in within that
            same time, because single sign-on answers for whoever holds a stolen session. Such a
            change is always ``fresh`` too, for whoever is not asked.
        maintenance_safe: The route writes nothing but its own report, so the superuser may
            use it during maintenance although its permission is not in
            ``MAINTENANCE_WRITABLE`` (only "Koppeling controleren", ADR 0038).
    """

    def __init__(
        self,
        permission: Permission,
        group_param: str | None = None,
        *,
        organisation_param: str | None = None,
        fresh: bool = False,
        proof: Proof | None = None,
        maintenance_safe: bool = False,
    ) -> None:
        """Store the declaration; it is also read by the route-coverage test."""
        self.permission = permission
        self.group_param = group_param
        self.organisation_param = organisation_param
        self.fresh = fresh or proof is not None
        self.proof = proof
        self.maintenance_safe = maintenance_safe

    async def __call__(
        self, request: Request, locale: Annotated[RequestLocale, Depends(request_locale)]
    ) -> AdminContext:
        """Resolve the principal and decide.

        On a group route the request's ``_()`` is scoped to the group, so the page shows the
        group's own word for the agent (ADR 0077); ``locale`` is the object the route receives.

        Raises:
            LoginRequired: Without a valid session.
            AccessDenied: When the matrix refuses.
            MaintenanceRefused: When the matrix allows a change but maintenance does not.
            ProvenLoginRequired: When everything allows it but the person must log in first.
        """
        principal = session_principal(request)
        if principal is None:
            raise LoginRequired
        await _note_activity(request, principal)
        # A real login is a recent one too, so nobody is sent to the provider twice.
        proof = self.proof is not None and self.proof.asks(principal) and proof_required(request)
        if self.fresh and not proof:
            require_recent_login(request)
        service = admin_service(request)
        if self.group_param is not None:
            slug = str(request.path_params[self.group_param])
            authorization = await service.authorize(principal, self.permission, group_slug=slug)
        elif self.organisation_param is not None:
            slug = str(request.path_params[self.organisation_param])
            authorization = await service.authorize(
                principal, self.permission, organisation_slug=slug
            )
        else:
            authorization = await service.authorize_anywhere(principal, self.permission)
        # ADR 0103 point 7: the decision line and every later line and event of the request say
        # under which role the admin acted.
        bind_actor_role(authorization.decision.role)
        log.info(
            "authz.decision",
            actor=principal.subject,
            permission=self.permission.value,
            target=target_text(authorization.target),
            target_group=authorization.target.group,
            target_organisation=authorization.target.organisation,
            allowed=authorization.decision.allowed,
            reason=authorization.decision.reason.value,
        )
        # ADR 0040: the rest of the request's log lines carry the target it acts on.
        bind_level(authorization.target.organisation, authorization.target.group)
        if authorization.group is not None:
            locale.gettext.scope_to(
                authorization.group.group.organisation_id, authorization.group.group.id
            )
        if not authorization.decision.allowed:
            raise AccessDenied
        # ADR 0138 point 6: from here the second lock admits the person's organisations only.
        narrow_tenant(TenantContext.for_principal(principal), principal.subject)
        if authorization.group is None:
            await _scope_to_organisation(service, principal, authorization, locale)
        if request.method not in READ_METHODS:
            await self._check_maintenance(request, principal, authorization.target)
        if proof:
            require_proven_login(request)
        return AdminContext(principal, authorization)

    async def _check_maintenance(
        self, request: Request, principal: Principal, target: Target
    ) -> None:
        """Raise ``MaintenanceRefused`` for a change that maintenance does not allow."""
        maintenance = maintenance_service(request)
        if not (await maintenance.status()).active:
            return
        decision = decide_in_maintenance(
            principal, self.permission, maintenance_safe=self.maintenance_safe
        )
        if decision.allowed:
            return
        log.info(
            "authz.maintenance_refused",
            actor=principal.subject,
            permission=self.permission.value,
            target=target_text(target),
            target_group=target.group,
            target_organisation=target.organisation,
        )
        await maintenance.refuse(principal, self.permission, target)
        raise MaintenanceRefused


def require_recent_login(request: Request) -> None:
    """Raise ``ReauthRequired`` when the login is older than the re-login limit.

    For a change and its forms (``RequirePermission(fresh=True)``), and for a page that shows
    its forms only to who may change something: the reading admin of the same page is not
    asked to sign in again. Also for showing a participant's contact details (ADR 0156 step 2).
    """
    clock: Clock = request.app.state.clock
    limit = timedelta(minutes=request.app.state.settings.admin_reauth_minutes)
    age = login_age(request, clock.now())
    if age is None or age > limit:
        raise ReauthRequired(return_path(request))


def require_proven_login(request: Request) -> None:
    """Raise ``ProvenLoginRequired`` when this installation asks a real login and there is none.

    For ``RequirePermission(proof=...)``, and for a route where the form decides whether the
    change is a heavy one (switching access on is, switching it off is not).
    """
    if proof_required(request) and not login_is_proven(request):
        raise ProvenLoginRequired(held_back=request.method not in READ_METHODS)


def proof_required(request: Request) -> bool:
    """Whether this installation asks a real login before a heavy change (class B, on)."""
    required: bool = request.app.state.settings.admin_proven_login_required
    return required


def login_is_proven(request: Request) -> bool:
    """Whether the person really logged in within the re-login limit (ADR 0162 point 5).

    The moment is that of the question the provider answered with a later ``auth_time``
    (ADR 0158); a login through single sign-on keeps the old moment, so it proves nothing new.
    """
    session = current_session(request)
    if session is None or session.proven_at is None:
        return False
    now: datetime = request.app.state.clock.now()
    limit = timedelta(minutes=request.app.state.settings.admin_reauth_minutes)
    return now - session.proven_at <= limit


def proof_url_function(request: Request, principal: Principal) -> Callable[[str], str | None]:
    """Return ``proof_url(asked)`` for templates: where to log in before a heavy change.

    ``asked`` is the ``Proof`` of the routes the page's forms post to, so the page and the route
    decide alike. The answer is ``None`` when ``principal`` need not log in again.
    """

    def proof_url(asked: str) -> str | None:
        needed = Proof(asked).asks(principal) and proof_required(request)
        if not needed or login_is_proven(request):
            return None
        back = quote(f"{return_path(request)}#login-first", safe="/")
        return f"/admin/login?proof=1&next={back}"

    return proof_url
