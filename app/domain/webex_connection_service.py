"""Reads and changes an organisation's own Webex connection (ADR 0131 points 1-3, 6-8).

    view(org)     ─► WebexConnection | None
    save(org)     ─► audit ─► sealed record        (a blank secret keeps the stored one; the
                                                    webhook secret is made with the first save)
    remove(org)   ─► audit ─► record and its tokens deleted
    register(org) ─► audit ─► the webhook secret if there is none ─► its webhooks at its own
                   address, and its contact center's subscription ─► audit the outcome (point 8)
    rotate(org)   ─► audit ─► new webhook secret, the one before kept for the overlap
                   ─► the webhooks updated in place ─► audit the outcome (point 7)
    move_contact_center_fields() ─► per organisation without a connection: the OAuth fields of
                   its ``webex_cc`` contact-center record copied once, audited
                   ``integration.moved`` (point 3); then the record's copy is deleted
                   (``ContactCenterConnectionService.contract_oauth_copies``, step 6)
    webhook_target(slug) ─► where ``/webhooks/webex/{organisation}`` stands, for the gate

Every change is authorised by ``integrations.manage`` for that organisation (ADR 0039 keeps it for
the superuser) and audited by field name, never by value. The secrets are sealed and write-only
(ADR 0008); this service never sees one.
"""

from collections.abc import Awaitable, Callable

from app.domain.admin import AdminService, record_change
from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Outcome, Source
from app.domain.authorization import Permission, Principal, Scope
from app.domain.contact_center import Registration
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import Clock, OrganisationWebhooks, UnitOfWork, WebexConnections
from app.domain.webex_connection import (
    WEBEX_FIELD,
    GroupLink,
    MeetingsVia,
    MovePlan,
    WebexConnection,
    WebexConnectionChange,
    WebexUsage,
    WebhookRegistration,
    meeting_hosts,
    meetings_via,
)
from app.domain.webhook_address import AddressState, WebhookTarget, find_target, set_pause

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
        webhooks: Returns what registers the organisation's webhooks (the integrations are
            rebuilt when the settings change); returning ``None``: nothing is registered.
        contact_center: Registers the organisation's contact-center address again, audited and
            remembered by its own service (``ContactCenterConnectionService.register``);
            ``None`` without a connection. Not given: the button leaves the contact center alone.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        connections: WebexConnections | None,
        webhooks: Callable[[], OrganisationWebhooks | None] = lambda: None,
        contact_center: Callable[[Principal, str], Awaitable[Registration | None]] | None = None,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._connections = connections
        self._webhooks = webhooks
        self._contact_center = contact_center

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
        """Return whether the organisation's address for the video platform exists (point 7).

        It exists when ``slug`` names an organisation with a Webex connection whose webhook secret
        is made. No permission is asked: the caller is the platform, authenticated by the
        signature this secret verifies. The address has no list of networks of its own: the
        installation's list for the video platform applies to it. Its pause is the connection's
        (``set_inbound``).

        Args:
            slug: The organisation's slug as it came in the address; any text.

        Returns:
            The organisation's id and secrets when the address exists. Otherwise ``found`` is
            false, and ``organisation`` names the slug only when that organisation exists.
        """
        connections = self._connections
        if connections is None:
            return WebhookTarget()

        async def state(organisation_id: int) -> AddressState:
            stored = await connections.get(organisation_id)
            return AddressState(inbound_enabled=stored is None or stored.inbound_enabled)

        return await find_target(
            slug, self._admin.organisation_id, connections.webhook_secrets, state
        )

    async def set_inbound(self, principal: Principal, organisation: str, *, enabled: bool) -> bool:
        """Pause or resume the organisation's address for the video platform (ADR 0124 point 9).

        As the contact center's: the state wanted is given, never toggled; audited by name
        (``webex_connection.pause`` or ``.resume``) and only when the state changes; nothing is
        registered and no secret is made.

        Returns:
            Whether the state changed.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``, ``integration_not_ready``
                and ``invalid_configuration`` naming ``connection`` without a connection.
        """
        organisation_id = await self._connected(principal, organisation)

        async def audit(action: str) -> None:
            await self._audit(principal, organisation, f"{AUDIT_KEY}.{action}")

        return await set_pause(
            self._ready(),
            organisation_id,
            enabled=enabled,
            now=self._clock.now(),
            audit=audit,
            missing=f"{WEBEX_FIELD}connection",
        )

    async def meeting_hosts(self, principal: Principal, organisation: str) -> tuple[str, ...]:
        """Return the host accounts of the organisation's groups with video, each once.

        Each needs its own set of the video platform's webhooks (``hostEmail`` filter); the
        registration and its check go by the same list.

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        await self._authorize(principal, organisation)
        return await self._hosts(organisation)

    async def _hosts(self, organisation: str) -> tuple[str, ...]:
        """Return the host accounts of the organisation's groups with video; no permission asked."""
        async with self._uow.read() as tx:
            groups = await tx.list_groups(Scope(organisations=frozenset({organisation})))
        return meeting_hosts(s.group for s in groups)

    async def register_webhooks(
        self, principal: Principal, organisation: str
    ) -> WebhookRegistration:
        """Register the organisation's webhooks at its own addresses (point 8).

        Its webhook secret is made first when the connection has none. The registrar creates and
        updates the video platform's webhooks and never deletes one; a ``webex_cc`` contact
        center's subscription is renewed at its own address, as at a save. Nothing at another
        address is touched. Audited
        (``webex_connection.register_webhooks``) before, and with the outcome after.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``, ``integration_not_ready``
                (no settings key) and ``invalid_configuration`` naming ``connection`` when the
                organisation has no Webex connection.
        """
        organisation_id = await self._connected(principal, organisation)
        await self._audit(principal, organisation, f"{AUDIT_KEY}.register_webhooks")
        await self._ready().ensure_webhook_secret(organisation_id, self._clock.now())
        meetings = await self._register(principal, organisation_id, organisation)
        contact_center = (
            await self._contact_center(principal, organisation) if self._contact_center else None
        )
        return WebhookRegistration(meetings, contact_center)

    async def rotate_webhook_secret(
        self, principal: Principal, organisation: str
    ) -> WebhookRegistration:
        """Make a new webhook secret and give it to the existing webhooks in place (point 7).

        The secret that was current keeps verifying for ``webhook_secret_overlap_minutes``
        (ADR 0124 point 8), so a delivery signed with it on the way is still accepted. The
        contact center's subscription has a secret of its own and is left alone.

        Raises:
            DomainError: as ``register_webhooks``.
        """
        organisation_id = await self._connected(principal, organisation)
        await self._audit(principal, organisation, f"{AUDIT_KEY}.rotate_webhook_secret")
        if not await self._ready().rotate_webhook_secret(organisation_id, self._clock.now()):
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, f"{WEBEX_FIELD}connection")
        return WebhookRegistration(await self._register(principal, organisation_id, organisation))

    async def _connected(self, principal: Principal, organisation: str) -> int:
        """Authorise, and refuse an organisation without a Webex connection; return its id."""
        organisation_id = await self._authorize(principal, organisation)
        if await self._ready().get(organisation_id) is None:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, f"{WEBEX_FIELD}connection")
        return organisation_id

    async def _register(
        self, principal: Principal, organisation_id: int, organisation: str
    ) -> Registration:
        """Register the webhooks of the organisation's host accounts and audit the outcome.

        The existing webhooks are given the current secret in place, after a rotation and after
        another Service App or host alike. The caller has authorised already.
        """
        registrar = self._webhooks()
        if registrar is None:
            return Registration.NOT_READY
        hosts = await self._hosts(organisation)
        outcome = await registrar.register_meetings(organisation_id, organisation, hosts)
        await self._audit(principal, organisation, f"{AUDIT_KEY}.register,outcome:{outcome.value}")
        return outcome

    async def move_contact_center_fields(self) -> int:
        """Make a connection from each ``webex_cc`` contact-center record not moved yet (point 3).

        In minor N+1 this is the last chance of a record that no start of minor N moved: the
        start-up deletes the copy right after it (``contract_oauth_copies``). A start that
        skipped minor N loses nothing that way.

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
