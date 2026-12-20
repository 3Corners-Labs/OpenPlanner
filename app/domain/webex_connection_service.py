"""Reads and changes an organisation's own Webex connection (ADR 0131 points 1-3, 6).

    view(org)   ─► WebexConnection | None
    save(org)   ─► audit ─► sealed record          (a blank secret keeps the stored one)
    remove(org) ─► audit ─► record and its tokens deleted
    webhook_target(slug) ─► the organisation's Meetings address, found or missing   (point 7)
    rotate_webhook_secret(org) ─► audit ─► new secret, the one before kept as the previous one
                                   ─► the existing webhooks updated in place        (points 7, 8)
    register_webhooks(org) ─► audit ─► the missing webhooks made, one set per host   (point 8)
    move()      ─► per organisation without one: the OAuth fields of its ``webex_cc``
                   contact-center record copied once, audited ``integration.moved`` (point 3)

Every change is authorised by ``integrations.manage`` for that organisation (ADR 0039 keeps it for
the superuser) and audited by field name, never by value. The secrets are sealed and write-only
(ADR 0008); this service never sees one.
"""

from collections.abc import Callable

from app.domain.admin import AdminService, record_change
from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Outcome, Source
from app.domain.authorization import Permission, Principal, Scope
from app.domain.contact_center import Registration
from app.domain.contact_center_connection import WebhookTarget
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import Clock, UnitOfWork, WebexConnections, WebexRegistrar
from app.domain.scheduling import is_slug
from app.domain.webex_connection import (
    WEBEX_FIELD,
    GroupLink,
    MeetingsVia,
    MovePlan,
    WebexConnection,
    WebexConnectionChange,
    WebexUsage,
    meetings_via,
    video_hosts,
)

PERMISSION = Permission.INTEGRATIONS_MANAGE
AUDIT_KEY = "webex_connection"
MOVED_EVENT = "integration.moved"
"""The system event of a connection that was made from a contact-center record (point 3); its
reason names what was made (``webex_connection``), never a value."""


class WebexConnectionService:
    """Reads and changes an organisation's Webex connection.

    Args:
        uow: Opens database transactions (organisation lookup and audit).
        clock: Current time.
        admin: Decides permissions.
        connections: The sealed connections; ``None`` without a settings key, when nothing can
            be sealed.
        registrar: Returns what registers the Meetings webhooks at the organisation's Webex
            organisation (the integrations are rebuilt when the settings change); returning
            ``None``: nothing can be registered.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        connections: WebexConnections | None,
        registrar: Callable[[], WebexRegistrar | None] | None = None,
    ) -> None:
        """Store the collaborators."""
        self._registrar = registrar or (lambda: None)
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._connections = connections

    @property
    def available(self) -> bool:
        """Whether connections can be kept at all (a settings key is configured)."""
        return self._connections is not None

    async def view(self, principal: Principal, organisation: str) -> WebexConnection | None:
        """Return the organisation's connection without secrets, or ``None``.

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        organisation_id = await self._authorize(principal, organisation)
        if self._connections is None:
            return None
        return await self._connections.get(organisation_id)

    async def usage(
        self, principal: Principal, organisation: str, *, installation: bool
    ) -> WebexUsage:
        """Return which connection makes new meetings, for which groups, and those made elsewhere.

        New meetings go through the organisation's connection once it is complete, else through
        the installation's Service App when it has one (``installation``; the rule of
        ``VideoChoice.for_new``); ``elsewhere`` counts the upcoming meetings the other one made
        (point 6).

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        organisation_id = await self._authorize(principal, organisation)
        stored = await self._connections.get(organisation_id) if self._connections else None
        via = meetings_via(stored, installation)
        current = organisation_id if via is MeetingsVia.OWN else None
        async with self._uow.read() as tx:
            groups = await tx.list_groups(Scope(organisations=frozenset({organisation})))
            elsewhere = await tx.count_meetings_elsewhere(
                organisation_id, current, self._clock.now()
            )
        linked = tuple(
            GroupLink(s.group.slug, s.group.name) for s in groups if s.group.video_enabled
        )
        return WebexUsage(via, linked, elsewhere)

    async def save(
        self, principal: Principal, organisation: str, change: WebexConnectionChange
    ) -> None:
        """Store the connection; audited by the names of the fields sent, never their values.

        Saving moves nothing (ADR 0131 point 6): a contact center of kind ``webex_cc`` signs in
        with it from its next token, and a meeting made before stays where it was made.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``, ``integration_not_ready``
                (no settings key); ``invalid_configuration`` naming ``missing_client_secret`` or
                ``missing_refresh_token`` when a new connection comes without one (no token can
                be had without both), or ``secrets_again`` when a change of client id or host
                does not send both secrets again: the stored ones never go to another Service
                App or host without being typed.
        """
        organisation_id = await self._authorize(principal, organisation)
        connections = self._ready()
        stored = await connections.get(organisation_id)
        if stored is None:
            for name, value in (
                ("client_secret", change.client_secret),
                ("refresh_token", change.refresh_token),
            ):
                if value is None:
                    raise DomainError(
                        ErrorCode.INVALID_CONFIGURATION, f"{WEBEX_FIELD}missing_{name}"
                    )
        elif change.moves(stored) and not change.sends_both_secrets:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, f"{WEBEX_FIELD}secrets_again")
        detail = ",".join([f"{AUDIT_KEY}.save", *change.secrets_sent])
        await self._audit(principal, organisation, detail)
        await connections.save(organisation_id, change, self._clock.now())

    async def remove(self, principal: Principal, organisation: str) -> None:
        """Remove the connection and its tokens; the organisation falls back to the installation's.

        Raises:
            DomainError: as ``save``.
        """
        organisation_id = await self._authorize(principal, organisation)
        connections = self._ready()
        await self._audit(principal, organisation, f"{AUDIT_KEY}.remove")
        await connections.delete(organisation_id)

    async def webhook_target(self, slug: str) -> WebhookTarget:
        """Return whether an organisation's Meetings webhook address exists (ADR 0131 point 7).

        It exists when ``slug`` names an organisation with a Webex connection that has its
        webhook secret. No permission is asked: the caller is the video platform, authenticated
        by the signature that this secret verifies.

        Args:
            slug: The organisation's slug as it came in the address; any text.

        Returns:
            The organisation's id and secrets when the address exists. Otherwise ``found`` is
            false, and ``organisation`` names the slug only when that organisation exists, so a
            slug a caller made up is never handed on.
        """
        if self._connections is None or not is_slug(slug):
            return WebhookTarget()
        organisation_id = await self._admin.organisation_id(slug)
        if organisation_id is None:
            return WebhookTarget()
        secrets = await self._connections.webhook_secrets(organisation_id)
        if secrets is None:
            return WebhookTarget(organisation=slug)
        return WebhookTarget(organisation_id, secrets, slug)

    async def rotate_webhook_secret(self, principal: Principal, organisation: str) -> Registration:
        """Generate a new webhook secret; the old one keeps verifying for the overlap.

        The secret that was current is kept, sealed, as the previous one for
        ``webhook_secret_overlap_minutes`` (ADR 0124 point 8). The existing webhooks are given the
        new secret in place, so no event is refused on the way (the video platform changes a
        webhook's secret without making it anew).

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``, ``integration_not_ready``
                (no settings key); ``invalid_configuration`` naming ``webex_connection.connection``
                when the organisation has no connection.
        """
        organisation_id = await self._authorize(principal, organisation)
        connections = self._ready()
        if await connections.get(organisation_id) is None:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, f"{WEBEX_FIELD}connection")
        await self._audit(principal, organisation, f"{AUDIT_KEY}.rotate_webhook_secret")
        await connections.rotate_webhook_secret(organisation_id, self._clock.now())
        return await self._register(principal, organisation_id, organisation)

    async def register_webhooks(self, principal: Principal, organisation: str) -> Registration:
        """Register the organisation's Meetings webhooks at its Webex organisation (point 8).

        One set per host account of its groups with video, at its own address; the secret is made
        first when the connection has none (a connection made before this step). It creates what
        is missing and gives the existing ones the current secret in place, so it also heals a
        rotation whose update at Webex failed. It never deletes, and never touches a registration
        at another address.

        Raises:
            DomainError: as ``rotate_webhook_secret``.
        """
        organisation_id = await self._authorize(principal, organisation)
        connections = self._ready()
        if await connections.get(organisation_id) is None:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, f"{WEBEX_FIELD}connection")
        if await connections.webhook_secrets(organisation_id) is None:
            await self._audit(principal, organisation, f"{AUDIT_KEY}.webhook_secret,made")
            await connections.ensure_webhook_secret(organisation_id, self._clock.now())
        return await self._register(principal, organisation_id, organisation)

    async def video_hosts(self, principal: Principal, organisation: str) -> list[str]:
        """Return the host accounts of the organisation's video groups, for its checks.

        Raises:
            DomainError: Without ``integrations.manage`` for the organisation.
        """
        await self._authorize(principal, organisation)
        return await self._video_hosts(organisation)

    async def _video_hosts(self, organisation: str) -> list[str]:
        """Return the lower-cased host accounts of the organisation's groups that have video."""
        async with self._uow.read() as tx:
            groups = await tx.list_groups(Scope(organisations=frozenset({organisation})))
        return video_hosts(summary.group for summary in groups)

    async def _register(
        self, principal: Principal, organisation_id: int, organisation: str
    ) -> Registration:
        """Register the organisation's address at its Webex organisation and audit the outcome."""
        registrar = self._registrar()
        hosts = await self._video_hosts(organisation)
        if registrar is None or not hosts:
            outcome = Registration.NOT_READY
        else:
            outcome = await registrar.register(organisation_id, organisation, hosts)
        await self._audit(principal, organisation, f"{AUDIT_KEY}.register,outcome:{outcome.value}")
        return outcome

    async def move_contact_center_fields(self) -> int:
        """Make a connection from each ``webex_cc`` contact-center record not moved yet (point 3).

        Run by the web process at start-up, by no one: it asks no permission. A record is moved
        once: an organisation whose record was moved before, also when its Webex connection was
        removed since, or whose contact center is of another kind, is left alone. Each move is a
        system event ``integration.moved`` for the organisation, written before the copy, as
        every change here is: a change without its event is worse than the reverse.

        Returns:
            How many connections were made.
        """
        if self._connections is None:
            return 0
        async with self._uow.read() as tx:
            organisations = await tx.list_organisations(Scope(everything=True))
        moved = 0
        for organisation in organisations:
            now = self._clock.now()
            plan = await self._connections.move_plan(organisation.id)
            if plan is MovePlan.NOTHING:
                # a move stopped before its secret was made: the next start makes it (a no-op else)
                await self._connections.ensure_webhook_secret(organisation.id, now)
                continue
            if plan is MovePlan.MAKE:
                async with self._uow.locked() as tx:
                    await tx.add_audit_event(
                        AuditEvent(
                            now,
                            SYSTEM_ACTOR,
                            MOVED_EVENT,
                            Outcome.SUCCESS,
                            AUDIT_KEY,
                            organisation.slug,
                            source=Source.SYSTEM,
                        )
                    )
                moved += 1
            await self._connections.move(organisation.id, plan, now)
            if plan is MovePlan.MAKE:  # its address works from the start, as for a new one
                await self._connections.ensure_webhook_secret(organisation.id, now)
        return moved

    def _ready(self) -> WebexConnections:
        """Return the sealed connections, or refuse when no settings key is configured."""
        if self._connections is None:
            raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "settings_key")
        return self._connections

    async def _audit(self, principal: Principal, organisation: str, detail: str) -> None:
        """Record the change first: a change without its event is worse than the reverse."""
        async with self._uow.locked() as tx:
            await record_change(
                tx, self._clock.now(), principal, PERMISSION, organisation, None, detail
            )

    async def _authorize(self, principal: Principal, organisation: str) -> int:
        """Authorise ``integrations.manage`` on the organisation; return its id."""
        return await self._admin.authorize_organisation(principal, PERMISSION, organisation)
