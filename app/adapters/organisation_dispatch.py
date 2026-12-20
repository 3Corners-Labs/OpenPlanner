"""Each organisation's own WxCC dispatcher and meetings, from its sealed connections.

ADR 0032 point 9 and ADR 0131 point 2.

An organisation with a connection of its own gets a ``WxccTasks`` on its own API host, signed
in with its own Service App. Who signs in is resolved once per call, as a ``ServiceAppSignIn``:

- a ``webex_cc`` connection of an organisation whose Webex connection is complete signs in with
  that one (ADR 0131 points 2-3, ``signs_in_with_webex``): its client, its refresh token, its
  access tokens under ``webex_tokens_name`` and its own Webex host when it has one;
- otherwise the contact-center record's own OAuth fields, with its access tokens under
  ``organisation_tokens_name``, at the installation's Webex host.

An organisation with a complete Webex connection also gets its own meetings (``video``): the
Webex Meetings API at the connection's host, through the same sign-in.

One ``WebexTokens`` per token record serves the dispatcher, the meetings and the Service App
check (``service_app_target``), so the Service App is never refreshed by two holders.
Dispatchers and token holders are built on first use and rebuilt when what they were built from
changes (a digest, never a second copy of the secrets).

A connection of another kind, or one without both OAuth secrets, gives no dispatcher: the
organisation's tasks then wait for it and never go to the installation's tenant
(``DispatcherChoice``).

The same signed-in tokens read the tenant's configuration for provisioning and, for *Apply*,
create objects in it (ADR 0132 steps 1-2, ``ContactCenterProvisioning``). A token the platform
refuses is refreshed once and the call repeated, for the reads as for the writes.
"""

import hashlib
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field

import httpx

from app.adapters.contact_center_connections import ConnectionCredentials, SealedConnections
from app.adapters.db.credentials import Secrets
from app.adapters.db.record_names import organisation_tokens_name, webex_tokens_name
from app.adapters.group_check import WxccSide
from app.adapters.webex_auth import AuthorizedClient, ServiceAppConfig, WebexTokens
from app.adapters.webex_connections import (
    SealedWebexConnections,
    WebexCredentials,
    api_base_of,
    oauth_url_of,
)
from app.adapters.webex_meetings import WebexMeetings
from app.adapters.webhook_registration import secret_update
from app.adapters.webhooks import WXCC_INBOUND
from app.adapters.wxcc import DESCRIPTOR, WxccTasks, wxcc_tasks
from app.adapters.wxcc_provisioning import (
    REFRESH_CODES,
    WxccWriter,
    configuration_base,
    read_inventory,
)
from app.adapters.wxcc_provisioning import wanted as wxcc_wanted
from app.domain.contact_center import ContactCenterKind, Registration
from app.domain.contact_center_provisioning import GroupNeeds, Inventory, Wanted
from app.domain.ports import (
    Clock,
    IntegrationError,
    OwnConnection,
    RequestLog,
)
from app.domain.security_log import SecurityLog
from app.domain.webex_connection import signs_in_with_webex


def _digest(parts: Iterable[str]) -> str:
    """Return the SHA-256 of ``parts``, to notice a change without keeping the secrets."""
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


@dataclass(frozen=True)
class ServiceAppSignIn:
    """Who signs in for an organisation, resolved once: the Service App and where it goes.

    Attributes:
        client_id: The Service App's client id.
        client_secret: Its client secret.
        refresh_token: Its refresh token.
        tokens_name: Where its access tokens are kept.
        webex_api_base: The Webex API base it signs in at and is checked against (``…/v1``).
    """

    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)
    tokens_name: str
    webex_api_base: str

    @property
    def complete(self) -> bool:
        """Whether tokens can be had: both secrets are there."""
        return bool(self.client_secret and self.refresh_token)

    @property
    def digest(self) -> str:
        """Return a digest of every field."""
        return _digest(
            (
                self.client_id,
                self.client_secret,
                self.refresh_token,
                self.tokens_name,
                self.webex_api_base,
            )
        )


@dataclass(frozen=True)
class ServiceAppTarget:
    """What the organisation's Service App check runs against (ADR 0131 point 10).

    Attributes:
        tokens: The organisation's token holder, the one its dispatcher uses.
        webex_api_base: The Webex API base of its connection.
        wxcc_api_base: The contact center's API host when it signs in with the connection;
            ``None``: no WxCC probes.
    """

    tokens: WebexTokens
    webex_api_base: str
    wxcc_api_base: str | None


@dataclass(frozen=True)
class _Built:
    """An organisation's signed-in tokens and dispatcher, and the digest they were built from."""

    digest: str
    tokens: WebexTokens
    dispatcher: WxccTasks


class OrganisationWxcc:
    """``OrganisationDispatchers`` for Webex Contact Center.

    Args:
        connections: The sealed connections.
        tokens: Where each organisation's access tokens are kept (``CredentialStore``).
        http: Shared HTTP client.
        clock: Current time.
        webex_api_base: The installation's Webex API base (``…/v1``), for a sign-in without a
            host of its own.
        security: Records a failing token refresh (ADR 0034).
        request_log: Receives every request (ADR 0068).
        webhook_base: Where the platforms call back (``Settings.webhook_base``), for the
            organisation's webhook address (CC-4d).
        webex: The organisations' own Webex connections (ADR 0131); ``None``: every
            contact-center record signs in with its own OAuth fields.
    """

    def __init__(
        self,
        connections: SealedConnections,
        tokens: Secrets,
        http: httpx.AsyncClient,
        clock: Clock,
        webex_api_base: str,
        security: SecurityLog | None = None,
        request_log: RequestLog | None = None,
        webhook_base: str = "",
        webex: SealedWebexConnections | None = None,
    ) -> None:
        """Store the collaborators; no dispatcher is built yet."""
        self._connections = connections
        self._tokens_store = tokens
        self._http = http
        self._clock = clock
        self._webex_api_base = webex_api_base.rstrip("/")
        self._security = security
        self._request_log = request_log
        self._webhook_base = webhook_base
        self._webex = webex
        self._held: dict[str, tuple[str, WebexTokens]] = {}
        self._built: dict[int, _Built] = {}

    async def own(self, organisation_id: int, kind: ContactCenterKind) -> OwnConnection | None:
        """Return the organisation's own connection, its WxCC dispatcher built or reused.

        ``None`` without a connection; a dispatcher of ``None`` when it cannot dispatch ``kind``.
        """
        credentials = await self._connections.credentials(organisation_id)
        if credentials is None:
            self._built.pop(organisation_id, None)
            return None
        built = await self._build(organisation_id, credentials, kind)
        return OwnConnection(built.dispatcher if built is not None else None)

    async def register(self, organisation_id: int, organisation: str) -> Registration:
        """Make WxCC send the organisation's events to its own address, with its secret (CC-4d).

        How a rotated secret reaches the platform is what the descriptor declares
        (``capabilities.webhook_secret_update``, ADR 0124 point 8): WxCC keeps a subscription's
        secret, so a new subscription is made before the old one is removed, and no event is
        refused on the way (``webhook_registration.SECRET_UPDATES`` is the one table).
        """
        credentials = await self._connections.credentials(organisation_id)
        secret = await self._connections.webhook_secret(organisation_id, ContactCenterKind.WEBEX_CC)
        if credentials is None or secret is None:
            return Registration.NOT_READY
        built = await self._build(organisation_id, credentials, ContactCenterKind.WEBEX_CC)
        if built is None:
            return Registration.NOT_READY
        client = AuthorizedClient(self._http, built.tokens, self._request_log)
        target = WXCC_INBOUND.organisation_url(self._webhook_base, organisation)
        try:
            update = secret_update(DESCRIPTOR.capabilities.webhook_secret_update)
            return await update(client, credentials.api_base_url, target, secret)
        except IntegrationError as error:
            return Registration.FAILED if error.retryable else Registration.REFUSED

    async def service_app_target(self, organisation_id: int) -> ServiceAppTarget | None:
        """Return what the organisation's Service App check runs against, or ``None``.

        ``None`` without a complete Webex connection. The tokens are the holder its dispatcher
        uses when the contact center signs in with the connection; the WxCC probes run only then.
        """
        webex = await self._complete_webex(organisation_id)
        if webex is None:
            return None
        sign_in = self._webex_sign_in(organisation_id, webex)
        credentials = await self._connections.credentials(organisation_id)
        signs_in = credentials is not None and signs_in_with_webex(credentials.kind, webex.view)
        return ServiceAppTarget(
            self._tokens(organisation_id, sign_in),
            sign_in.webex_api_base,
            credentials.api_base_url if signs_in and credentials is not None else None,
        )

    async def video(self, organisation_id: int) -> WebexMeetings | None:
        """Return the organisation's own meetings; ``None`` without a complete Webex connection.

        The Webex Meetings API at the connection's host, signed in with the one token holder the
        organisation's dispatcher and check use (ADR 0131 point 2). Its bookings' meetings and
        the group check's probe meetings both come from here (``OrganisationVideo``,
        ``CheckSides``).
        """
        webex = await self._complete_webex(organisation_id)
        if webex is None:
            return None
        sign_in = self._webex_sign_in(organisation_id, webex)
        client = AuthorizedClient(
            self._http, self._tokens(organisation_id, sign_in), self._request_log
        )
        return WebexMeetings(client, sign_in.webex_api_base, self._clock)

    async def wxcc_side(self, organisation_id: int) -> WxccSide | None:
        """Return the group check's contact-center side of the organisation (``CheckSides``).

        A ``webex_cc`` connection that cannot dispatch yet is still its side, without a
        dispatcher: the check then reports why it cannot sign in, and never checks the
        installation's tenant in its place (as ``DispatcherChoice`` never dispatches there).
        """
        credentials = await self._connections.credentials(organisation_id)
        if credentials is None or credentials.kind is not ContactCenterKind.WEBEX_CC:
            return None
        base = credentials.api_base_url
        built = await self._build(organisation_id, credentials, ContactCenterKind.WEBEX_CC)
        if built is not None:
            return WxccSide(built.tokens, base, built.dispatcher)
        sign_in = await self._sign_in(organisation_id, credentials)
        return WxccSide(self._tokens(organisation_id, sign_in), base, None)

    async def _complete_webex(self, organisation_id: int) -> WebexCredentials | None:
        """Return the organisation's Webex connection when it is complete, else ``None``."""
        webex = await self._webex.credentials(organisation_id) if self._webex else None
        return webex if webex is not None and webex.view.complete else None

    async def _sign_in(
        self, organisation_id: int, credentials: ConnectionCredentials
    ) -> ServiceAppSignIn:
        """Return who signs in for the contact-center connection: the one place that decides."""
        webex = await self._webex.credentials(organisation_id) if self._webex else None
        if webex is not None and signs_in_with_webex(credentials.kind, webex.view):
            return self._webex_sign_in(organisation_id, webex)
        return ServiceAppSignIn(
            credentials.client_id,
            credentials.client_secret,
            credentials.refresh_token,
            organisation_tokens_name(organisation_id),
            self._webex_api_base,
        )

    def _webex_sign_in(self, organisation_id: int, webex: WebexCredentials) -> ServiceAppSignIn:
        """Return the sign-in of a Webex connection: at its own host, or the installation's."""
        return ServiceAppSignIn(
            webex.client_id,
            webex.client_secret,
            webex.refresh_token,
            webex_tokens_name(organisation_id),
            api_base_of(webex.api_base_url) if webex.api_base_url else self._webex_api_base,
        )

    def _tokens(self, organisation_id: int, sign_in: ServiceAppSignIn) -> WebexTokens:
        """Return the one token holder of ``sign_in``'s token record, built or reused.

        Held per token record, not per organisation: a contact center with its own OAuth fields
        and the organisation's Webex connection each keep theirs, so a check of the one never
        replaces the holder the dispatcher of the other uses.
        """
        held = self._held.get(sign_in.tokens_name)
        if held is not None and held[0] == sign_in.digest:
            return held[1]
        config = ServiceAppConfig(
            client_id=sign_in.client_id,
            client_secret=sign_in.client_secret,
            bootstrap_refresh_token=sign_in.refresh_token,
            oauth_url=oauth_url_of(sign_in.webex_api_base),
        )
        tokens = WebexTokens(
            config, self._http, self._tokens_store, self._clock, self._security, sign_in.tokens_name
        )
        self._held[sign_in.tokens_name] = (sign_in.digest, tokens)
        return tokens

    def supports(self, kind: ContactCenterKind) -> bool:
        """Whether connections of ``kind`` are provisioned here: Webex Contact Center only."""
        return kind is ContactCenterKind.WEBEX_CC

    def wanted(
        self, prefix: str, groups: Sequence[GroupNeeds], skill_codes: Sequence[str]
    ) -> tuple[Wanted, ...]:
        """Return the objects ``groups`` need in a WxCC tenant (``wxcc_provisioning.wanted``)."""
        return wxcc_wanted(prefix, groups, skill_codes)

    async def inventory(self, organisation_id: int) -> Inventory | None:
        """Read the organisation's tenant with its own Service App; ``None`` without tokens.

        A refused token is refreshed once and the tenant read again (ADR 0132 step 2).

        Raises:
            IntegrationError: When the token is refused twice or the tenant cannot be read.
        """
        found = await self._provisioning_tokens(organisation_id)
        if found is None:
            return None
        tokens, base_url = found
        return await _refreshing(tokens, lambda token: read_inventory(self._http, token, base_url))

    async def writer(self, organisation_id: int, organisation: str) -> WxccWriter | None:
        """Return what creates objects in the organisation's tenant; ``None`` without tokens.

        Its calls go through ``AuthorizedClient``, which refreshes a refused token once. A
        conversation's asset gets the organisation's message address and its current secret,
        read from the sealed record and never shown (ADR 0132 point 9).

        Raises:
            IntegrationError: When the token is refused twice or the tenant cannot be reached.
        """
        found = await self._provisioning_tokens(organisation_id)
        if found is None:
            return None
        tokens, base_url = found
        base = await _refreshing(
            tokens, lambda token: configuration_base(self._http, token, base_url)
        )
        secrets = await self._connections.message_secrets(
            organisation_id, ContactCenterKind.WEBEX_CC
        )
        webhook = (
            (WXCC_INBOUND.messages_url(self._webhook_base, organisation), secrets.current)
            if secrets is not None and secrets.current
            else None
        )
        client = AuthorizedClient(self._http, tokens, self._request_log)
        return WxccWriter(client, base, webhook)

    async def _provisioning_tokens(self, organisation_id: int) -> tuple[WebexTokens, str] | None:
        """Return the organisation's token holder and API host, or ``None`` without tokens."""
        credentials = await self._connections.credentials(organisation_id)
        if credentials is None:
            return None
        built = await self._build(organisation_id, credentials, ContactCenterKind.WEBEX_CC)
        if built is None:
            return None
        return built.tokens, credentials.api_base_url

    async def _build(
        self, organisation_id: int, credentials: ConnectionCredentials, kind: ContactCenterKind
    ) -> _Built | None:
        """Return the organisation's tokens and dispatcher, built or reused; ``None`` if none."""
        sign_in = await self._sign_in(organisation_id, credentials)
        if (
            credentials.kind is not ContactCenterKind.WEBEX_CC
            or kind is not ContactCenterKind.WEBEX_CC
            or not sign_in.complete
        ):
            self._built.pop(organisation_id, None)
            return None
        digest = _digest((credentials.api_base_url, sign_in.digest))
        built = self._built.get(organisation_id)
        if built is not None and built.digest == digest:
            return built
        tokens = self._tokens(organisation_id, sign_in)
        dispatcher = wxcc_tasks(
            tokens, self._http, self._clock, credentials.api_base_url, self._request_log
        )
        self._built[organisation_id] = _Built(digest, tokens, dispatcher)
        return self._built[organisation_id]


async def _refreshing[T](tokens: WebexTokens, call: Callable[[str], Awaitable[T]]) -> T:
    """Run ``call`` with an access token; after a refusal of it, once more with a fresh one.

    The configuration API's readers take a token, not a client, so they cannot refresh it
    themselves the way ``AuthorizedClient`` does (ADR 0132 step 2).
    """
    try:
        return await call(await tokens.access_token())
    except IntegrationError as error:
        if error.code not in REFRESH_CODES:
            raise
    return await call(await tokens.access_token(refresh=True))
