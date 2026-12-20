"""Use cases of the organisation identity providers (ADR 0083 step 2).

The superuser registers a provider for an organisation, changes it, switches it on or off,
rotates its signing key and deletes it (``identity_providers.manage``, locked, fresh login).
An organisation admin and an auditor see the status of their own organisation's providers
(``identity_providers.view``). Every change is audited with the provider key, never a secret
(point 4); a refused discovery check is audited too, with its reason, so the log shows why a
registration did not go through.

    overview / provider      identity_providers.view     status, never a secret
    create                   identity_providers.manage   discovery check, key pair or secret
    update                   identity_providers.manage   re-check when the address changes
    set_enabled / delete     identity_providers.manage
    rotate_key               identity_providers.manage   old key published 24 h longer
    published_keys           (public)                    the JWKS of every provider
    record_test_login        identity_providers.manage   the verdict of a guided test login
    claim_domain             identity_providers.manage   step 3: a domain, refused on the suffix
    verify_domain            identity_providers.manage   step 3: look up the TXT record now
    remove_domain            identity_providers.manage   step 3

The provider itself is never called from here: the adapter fetches the discovery document
through the outbound guard (``DiscoveryFetcher``) and the domain checks it (point 7).
"""

import secrets
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import timedelta

from app.domain.admin import AdminService, require
from app.domain.audit import AuditEvent, Outcome
from app.domain.authorization import Permission, Principal, Scope
from app.domain.errors import DomainError, ErrorCode
from app.domain.identity import PLATFORM
from app.domain.identity_providers import (
    DiscoveryRefusedError,
    OrganisationProvider,
    ProviderDraft,
    SigningKey,
    check_discovery,
    issuer_of,
    jwks,
    validate_secret,
)
from app.domain.idp_setup import RouteCheck, RouteReason, check_route
from app.domain.login_domains import (
    DEFAULT_GRACE,
    DomainClaim,
    DomainState,
    checked,
    lookup_record,
    normalise_domain,
    refusal_of_claim,
    refusal_of_identity,
    suffix_conflicts,
)
from app.domain.organisations import organisation_by_slug
from app.domain.ports import (
    Clock,
    DiscoveryFetcher,
    IdentityError,
    MailDomainResolver,
    SigningKeys,
    Transaction,
    UnitOfWork,
)
from app.domain.scheduling import Organisation
from app.domain.user_names import DEFAULT_SUFFIX

CREATED_EVENT = "idp.created"
UPDATED_EVENT = "idp.updated"
ENABLED_EVENT = "idp.enabled"
DISABLED_EVENT = "idp.disabled"
DELETED_EVENT = "idp.deleted"
KEY_ROTATED_EVENT = "idp.key_rotated"
TEST_LOGIN_EVENT = "idp.test_login"
DOMAIN_CLAIMED_EVENT = "idp.domain_claimed"
DOMAIN_VERIFIED_EVENT = "idp.domain_verified"
DOMAIN_FAILED_EVENT = "idp.domain_failed"
DOMAIN_REMOVED_EVENT = "idp.domain_removed"
"""The audit actions of ADR 0083 point 4; the detail names the provider key (and domain)."""

TOKEN_BYTES = 32
"""Random bytes of a domain's verification token (point 10; fixed)."""

_VIEW = Permission.IDENTITY_PROVIDERS_VIEW
_MANAGE = Permission.IDENTITY_PROVIDERS_MANAGE

_CHANGEABLE = (
    "name",
    "discovery_url",
    "client_id",
    "client_auth",
    "scopes",
    "entitlement_claim",
    "entitlement_prefix",
    "mfa_policy",
    "mfa_amr_values",
    "mfa_acr_values",
)
"""The fields of a draft an update may change; the key is fixed after creation."""


@dataclass(frozen=True)
class ProviderOverview:
    """An organisation with its providers, for the *Login* sub-tab."""

    organisation: Organisation
    providers: list[OrganisationProvider]
    limit: int
    """How many providers the organisation may have (``idp_max_per_organisation``)."""
    claims: list[DomainClaim] = field(default_factory=list)
    """The domains claimed by those providers."""
    routing: bool = False
    """Whether the host allows organisation providers (``ORGANISATION_IDPS_ENABLED``)."""


@dataclass(frozen=True)
class ProviderDetail:
    """One provider with the public side of its keys."""

    organisation: Organisation
    provider: OrganisationProvider
    keys: list[SigningKey]
    domains: list[DomainClaim] = field(default_factory=list)

    @property
    def current_key(self) -> SigningKey | None:
        """The key the provider signs with now, if it has one."""
        return next((k for k in self.keys if k.retired_at is None), None)


class IdentityProviderService:
    """Application service of the organisation providers.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        admin: Authorises and audits refusals.
        discovery: Fetches discovery documents through the outbound guard; ``None`` when the
            web process cannot reach out, which refuses every registration.
        keys: Generates signing key pairs.
        limit: Returns ``idp_max_per_organisation`` (class C, read at every call).
        platform_discovery_url: Returns the platform provider's discovery URL, whose issuer
            no organisation provider may share (point 7).
        on_change: Called with the provider key after every change, so a cached adapter is
            rebuilt.
        resolver: Looks up the TXT records that prove a domain (step 3).
        login_suffix: Returns ``bundled_idp_login_suffix``, which no provider may claim
            (ADR 0106 point 9).
        grace: Returns how long a lost record is tolerated (``idp_domain_grace_days``).
        routing: Returns ``ORGANISATION_IDPS_ENABLED``: whether logins go to organisation
            providers at all (step 3c).
        production: ``ENVIRONMENT=prod``; outside it a domain under a test TLD needs no TXT
            record (point 12).
    """

    def __init__(  # noqa: PLR0913
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        discovery: DiscoveryFetcher | None,
        keys: SigningKeys,
        *,
        limit: Callable[[], int],
        platform_discovery_url: Callable[[], str | None],
        on_change: Callable[[str], None] = lambda _: None,
        resolver: MailDomainResolver | None = None,
        login_suffix: Callable[[], str] = lambda: DEFAULT_SUFFIX,
        grace: Callable[[], timedelta] = lambda: DEFAULT_GRACE,
        routing: Callable[[], bool] = lambda: False,
        production: bool = True,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._discovery = discovery
        self._keys = keys
        self._limit = limit
        self._platform_discovery_url = platform_discovery_url
        self._on_change = on_change
        self._resolver = resolver
        self._login_suffix = login_suffix
        self._grace = grace
        self._routing = routing
        self._production = production

    # --- reading -------------------------------------------------------------------------

    async def overview(self, principal: Principal, slug: str) -> ProviderOverview:
        """Return the organisation's providers.

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        require(await self._admin.authorize(principal, _VIEW, organisation_slug=slug))
        async with self._uow.read() as tx:
            organisation = await organisation_by_slug(tx, slug)
            providers = [
                p for p in await tx.list_identity_providers(_everything()) if p.organisation == slug
            ]
            keys = {p.key for p in providers}
            claims = [c for c in await tx.list_login_domains(_everything()) if c.provider in keys]
        return ProviderOverview(organisation, providers, self._limit(), claims, self._routing())

    async def check_route(self, principal: Principal, slug: str, address: str) -> RouteCheck:
        """Return where a login with ``address`` would go and why, for the authentication page.

        Reads the same providers and domains as the login page, so the answer is the login's.
        The address is neither stored nor logged; the result holds its domain only. A provider
        of another organisation is reported as ``foreign`` without its key when the login page
        would send the address there, and as no claim at all otherwise (B11, B16).

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        require(await self._admin.authorize(principal, _VIEW, organisation_slug=slug))
        async with self._uow.read() as tx:
            await organisation_by_slug(tx, slug)
            providers = await tx.list_identity_providers(_everything())
            claims = await tx.list_login_domains(_everything())
            suffixes = await self._suffixes(tx)
        found = check_route(address, providers, claims, suffixes, routing=self._routing())
        mine = {p.key for p in providers if p.organisation == slug}
        if found.provider and found.provider not in mine:
            if found.reason is RouteReason.PROVIDER:
                return replace(found, provider="", foreign=True)
            # No more than the login page shows: an unverified or switched-off claim of
            # another organisation is not told apart from no claim at all (B16).
            return RouteCheck(PLATFORM, RouteReason.NO_DOMAIN_MATCH, found.domain)
        return found

    async def provider(self, principal: Principal, slug: str, key: str) -> ProviderDetail:
        """Return one provider of the organisation with its keys.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or
                ``identity_provider_not_found``.
        """
        require(await self._admin.authorize(principal, _VIEW, organisation_slug=slug))
        async with self._uow.read() as tx:
            organisation = await organisation_by_slug(tx, slug)
            provider = await _provider_of(tx, slug, key)
            keys = await tx.get_signing_keys(key)
            domains = await tx.list_login_domains(_everything(), key)
        return ProviderDetail(organisation, provider, keys, domains)

    async def published_keys(self) -> dict[str, list[dict[str, str]]]:
        """Return the JWKS of every provider: current keys and those retired within a day."""
        now = self._clock.now()
        async with self._uow.read() as tx:
            keys = await tx.published_signing_keys(now)
        return jwks([k for k in keys if k.published(now)])

    # --- changing ------------------------------------------------------------------------

    async def create(
        self, principal: Principal, slug: str, draft: ProviderDraft, secret: str | None
    ) -> OrganisationProvider:
        """Register a provider for the organisation, switched off.

        ``private_key_jwt`` gets a generated key pair; ``client_secret_basic`` needs
        ``secret``. The discovery document is fetched and checked first.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``,
                ``identity_provider_limit_reached``, ``idp_key_taken``,
                ``invalid_configuration`` (``client_secret``), ``discovery_refused``,
                ``issuer_taken`` or ``integration_not_ready`` (no outbound fetcher).
        """
        require(await self._admin.authorize(principal, _MANAGE))
        if draft.client_auth.needs_secret:
            validate_secret(secret or "")
        issuer = await self._checked_issuer(principal, slug, draft, CREATED_EVENT)
        now = self._clock.now()
        generated = self._keys.generate() if draft.client_auth.needs_key else None
        async with self._uow.locked() as tx:
            organisation = await organisation_by_slug(tx, slug)
            others = [
                p for p in await tx.list_identity_providers(_everything()) if p.key != draft.key
            ]
            if await tx.get_identity_provider(draft.key) is not None:
                raise DomainError(ErrorCode.IDP_KEY_TAKEN, "key")
            if sum(p.organisation == slug for p in others) >= self._limit():
                raise DomainError(ErrorCode.IDENTITY_PROVIDER_LIMIT_REACHED)
            self._check_issuer_unique(issuer, others)
            provider = await tx.add_identity_provider(
                OrganisationProvider(
                    id=None,
                    organisation=organisation.slug,
                    key=draft.key,
                    name=draft.name,
                    discovery_url=draft.discovery_url,
                    issuer=issuer,
                    client_id=draft.client_id,
                    client_auth=draft.client_auth,
                    scopes=draft.scopes,
                    entitlement_claim=draft.entitlement_claim,
                    entitlement_prefix=draft.entitlement_prefix,
                    mfa_policy=draft.mfa_policy,
                    mfa_amr_values=draft.mfa_amr_values,
                    mfa_acr_values=draft.mfa_acr_values,
                    enabled=False,
                    secret_set=secret is not None,
                    created_at=now,
                    updated_at=now,
                    checked_at=now,
                ),
                secret if draft.client_auth.needs_secret else None,
            )
            if generated is not None:
                await tx.add_signing_key(provider.key, generated, now)
            await self._audit(tx, principal, CREATED_EVENT, provider, f"key:{provider.key}")
        self._on_change(provider.key)
        return provider

    async def update(
        self,
        principal: Principal,
        slug: str,
        key: str,
        draft: ProviderDraft,
        secret: str | None,
    ) -> list[str]:
        """Change a provider; return the names of the fields that changed.

        A changed discovery address is checked again. Switching to ``private_key_jwt``
        generates a key pair when the provider has none; switching to
        ``client_secret_basic`` needs a secret unless one is stored. A blank secret keeps the
        stored one.

        Raises:
            DomainError: As ``create``, and ``identity_provider_not_found``.
        """
        require(await self._admin.authorize(principal, _MANAGE))
        if draft.key != key:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "key")
        if secret is not None:
            validate_secret(secret)
        async with self._uow.read() as tx:
            current = await _provider_of(tx, slug, key)
        changed = [f for f in _CHANGEABLE if getattr(current, f) != getattr(draft, f)]
        if secret is not None:
            changed.append("client_secret")
        if draft.client_auth.needs_secret and secret is None and not current.secret_set:
            raise DomainError(ErrorCode.INVALID_CONFIGURATION, "client_secret")
        if not changed:
            return []
        rechecked = "discovery_url" in changed or "client_auth" in changed
        issuer = (
            await self._checked_issuer(principal, slug, draft, UPDATED_EVENT)
            if rechecked
            else current.issuer
        )
        now = self._clock.now()
        async with self._uow.locked() as tx:
            stored = await _provider_of(tx, slug, key)
            others = [p for p in await tx.list_identity_providers(_everything()) if p.key != key]
            self._check_issuer_unique(issuer, others)
            updated = replace(
                stored,
                name=draft.name,
                discovery_url=draft.discovery_url,
                issuer=issuer,
                client_id=draft.client_id,
                client_auth=draft.client_auth,
                scopes=draft.scopes,
                entitlement_claim=draft.entitlement_claim,
                entitlement_prefix=draft.entitlement_prefix,
                mfa_policy=draft.mfa_policy,
                mfa_amr_values=draft.mfa_amr_values,
                mfa_acr_values=draft.mfa_acr_values,
                secret_set=stored.secret_set or secret is not None,
                updated_at=now,
                checked_at=now if rechecked else stored.checked_at,
            )
            await tx.save_identity_provider(updated, secret)
            if updated.needs_key and not any(
                k.retired_at is None for k in await tx.get_signing_keys(key)
            ):
                await tx.add_signing_key(key, self._keys.generate(), now)
                changed.append("signing_key")
            await self._audit(tx, principal, UPDATED_EVENT, updated, ",".join(changed))
        self._on_change(key)
        return changed

    async def set_enabled(self, principal: Principal, slug: str, key: str, enabled: bool) -> bool:
        """Switch the provider on or off; return whether that changed anything.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or
                ``identity_provider_not_found``.
        """
        require(await self._admin.authorize(principal, _MANAGE))
        async with self._uow.locked() as tx:
            provider = await _provider_of(tx, slug, key)
            if provider.enabled == enabled:
                return False
            updated = replace(provider, enabled=enabled, updated_at=self._clock.now())
            await tx.save_identity_provider(updated, None)
            event = ENABLED_EVENT if enabled else DISABLED_EVENT
            await self._audit(tx, principal, event, updated, f"key:{key}")
        self._on_change(key)
        return True

    async def delete(self, principal: Principal, slug: str, key: str) -> None:
        """Remove the provider with its secret and keys; its sessions end (step 3).

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or
                ``identity_provider_not_found``.
        """
        require(await self._admin.authorize(principal, _MANAGE))
        async with self._uow.locked() as tx:
            provider = await _provider_of(tx, slug, key)
            await tx.delete_identity_provider(key)
            await self._audit(tx, principal, DELETED_EVENT, provider, f"key:{key}")
        self._on_change(key)

    async def rotate_key(self, principal: Principal, slug: str, key: str) -> SigningKey:
        """Generate a new signing key; the old one stays published for ``KEY_OVERLAP``.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``,
                ``identity_provider_not_found`` or ``invalid_configuration`` (the provider
                authenticates with a secret, so it has no key to rotate).
        """
        require(await self._admin.authorize(principal, _MANAGE))
        generated = self._keys.generate()
        now = self._clock.now()
        async with self._uow.locked() as tx:
            provider = await _provider_of(tx, slug, key)
            if not provider.needs_key:
                raise DomainError(ErrorCode.INVALID_CONFIGURATION, "client_auth")
            await tx.add_signing_key(key, generated, now)
            await tx.retire_signing_keys(key, keep=generated.kid, at=now)
            await tx.save_identity_provider(replace(provider, updated_at=now), None)
            await self._audit(tx, principal, KEY_ROTATED_EVENT, provider, f"key:{key}")
        self._on_change(key)
        return SigningKey(key, generated.kid, generated.public_jwk, now)

    async def record_test_login(
        self, principal: Principal, slug: str, key: str, *, reason: str = ""
    ) -> None:
        """Audit the verdict of a guided test login (point 9); ``reason`` says what failed."""
        require(await self._admin.authorize(principal, _MANAGE))
        outcome = Outcome.SUCCESS if not reason else Outcome.FAILURE
        await self._admin.record(
            principal.subject, TEST_LOGIN_EVENT, outcome, reason, slug, None, f"key:{key}"
        )

    # --- helpers -------------------------------------------------------------------------

    async def _suffixes(self, tx: Transaction) -> tuple[str, ...]:
        """Return the current platform suffix and the retired ones accounts may still carry.

        All of them are reserved and go to the platform provider (ADR 0106 points 9 and 10).
        """
        retired = await tx.retired_login_suffixes()
        return (self._login_suffix(), *(r.suffix for r in retired))

    async def claim_domain(
        self, principal: Principal, slug: str, key: str, text: str
    ) -> DomainClaim:
        """Claim an e-mail domain for the provider; it routes only once verified (point 10).

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``,
                ``identity_provider_not_found``, ``idp_domain_invalid``,
                ``idp_domain_reserved`` (the platform suffix, ADR 0106 point 9),
                ``idp_domain_taken`` or ``idp_domain_limit``.
        """
        require(await self._admin.authorize(principal, _MANAGE))
        domain = normalise_domain(text)
        async with self._uow.locked() as tx:
            provider = await _provider_of(tx, slug, key)
            claims = await tx.list_login_domains(_everything())
            refusal = refusal_of_claim(domain, key, claims, await self._suffixes(tx))
            if refusal is not None:
                raise DomainError(refusal, "domain")
            claim = await tx.add_login_domain(
                DomainClaim(
                    None,
                    key,
                    domain,
                    secrets.token_urlsafe(TOKEN_BYTES),
                    DomainState.PENDING,
                    self._clock.now(),
                )
            )
            await self._audit(
                tx, principal, DOMAIN_CLAIMED_EVENT, provider, f"key:{key},domain:{domain}"
            )
        return claim

    async def verify_domain(
        self, principal: Principal, slug: str, key: str, claim_id: int
    ) -> DomainClaim:
        """Look up the claim's TXT record now and store what it shows (point 10).

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``,
                ``identity_provider_not_found`` or ``idp_domain_not_found``.
        """
        require(await self._admin.authorize(principal, _MANAGE))
        async with self._uow.read() as tx:
            await _provider_of(tx, slug, key)
            claim = _claim_of(await tx.list_login_domains(_everything(), key), claim_id)
        found = await lookup_record(claim, self._resolver, production=self._production)
        async with self._uow.locked() as tx:
            provider = await _provider_of(tx, slug, key)
            claim = _claim_of(await tx.list_login_domains(_everything(), key), claim_id)
            after = checked(claim, found, self._clock.now(), self._grace())
            await tx.save_login_domain(after)
            if after.state is not claim.state:
                event = (
                    DOMAIN_VERIFIED_EVENT
                    if after.state is DomainState.VERIFIED
                    else DOMAIN_FAILED_EVENT
                )
                detail = f"key:{key},domain:{claim.domain},state:{after.state.value}"
                await self._audit(tx, principal, event, provider, detail)
        if after.state.routes != claim.state.routes:
            self._on_change(key)
        return after

    async def remove_domain(self, principal: Principal, slug: str, key: str, claim_id: int) -> None:
        """Stop routing a domain to the provider and release the claim.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``,
                ``identity_provider_not_found`` or ``idp_domain_not_found``.
        """
        require(await self._admin.authorize(principal, _MANAGE))
        async with self._uow.locked() as tx:
            provider = await _provider_of(tx, slug, key)
            claim = _claim_of(await tx.list_login_domains(_everything(), key), claim_id)
            await tx.delete_login_domain(claim_id)
            await self._audit(
                tx, principal, DOMAIN_REMOVED_EVENT, provider, f"key:{key},domain:{claim.domain}"
            )
        self._on_change(key)

    # --- the login (step 3c, no principal: nobody is logged in yet) ------------------------

    async def offers_choice(self) -> bool:
        """Return whether the login page asks for the address first (point 13).

        Only when the host allows organisation providers and at least one switched-on
        provider has a routing domain; otherwise ``/admin/login`` goes straight to the
        platform provider, as before.
        """
        if not self._routing():
            return False
        async with self._uow.read() as tx:
            claims = await tx.list_login_domains(_everything())
            providers = {p.key: p for p in await tx.list_identity_providers(_everything())}
        return any(
            c.state.routes and c.provider in providers and providers[c.provider].enabled
            for c in claims
        )

    async def login_provider(self, identifier: str) -> OrganisationProvider | None:
        """Return the organisation provider a login with ``identifier`` goes to, if any.

        Only the domain of the address counts; the address itself is neither stored nor
        logged (point 13, B12). The reserved suffix of the bundled provider and every address
        without a routing domain go to the platform provider (``None``). The decision is
        ``check_route``, the same the authentication page shows.
        """
        async with self._uow.read() as tx:
            providers = await tx.list_identity_providers(_everything())
            claims = await tx.list_login_domains(_everything())
            suffixes = await self._suffixes(tx)
        found = check_route(identifier, providers, claims, suffixes, routing=self._routing())
        if found.reason is not RouteReason.PROVIDER:
            return None
        return next((p for p in providers if p.key == found.target), None)

    async def live_provider(self, key: str) -> OrganisationProvider | None:
        """Return the switched-on provider ``key`` while the host allows them, else ``None``."""
        if not self._routing():
            return None
        async with self._uow.read() as tx:
            provider = await tx.get_identity_provider(key)
        return provider if provider is not None and provider.enabled else None

    async def identity_refusal(
        self, key: str, email: str | None, verified: bool | None
    ) -> str | None:
        """Return why provider ``key`` may not sign in this address, or ``None`` (point 15)."""
        async with self._uow.read() as tx:
            claims = await tx.list_login_domains(_everything(), key)
        return refusal_of_identity(email, verified, key, claims)

    async def platform_status(self) -> list[tuple[OrganisationProvider, list[DomainClaim]]]:
        """Return every organisation provider with its domains, for *System status* (step 4).

        Read-only and without a principal: the System status page is behind
        ``settings.platform.view`` already. Never a secret or a key.
        """
        async with self._uow.read() as tx:
            providers = await tx.list_identity_providers(_everything())
            claims = await tx.list_login_domains(_everything())
        return [(p, [c for c in claims if c.provider == p.key]) for p in providers]

    @property
    def routing(self) -> bool:
        """Whether the host allows organisation providers (``ORGANISATION_IDPS_ENABLED``)."""
        return self._routing()

    async def suffix_conflicts(self, suffix: str) -> bool:
        """Return whether a provider claims a domain overlapping ``suffix`` (ADR 0106 point 9)."""
        async with self._uow.read() as tx:
            return suffix_conflicts(suffix, await tx.list_login_domains(_everything()))

    async def _checked_issuer(
        self, principal: Principal, slug: str, draft: ProviderDraft, event: str
    ) -> str:
        """Fetch and check the discovery document; audit a refusal with its reason.

        Raises:
            DomainError: ``integration_not_ready`` without a fetcher, ``discovery_refused``
                otherwise (field ``discovery_url``).
        """
        if self._discovery is None:
            raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "discovery_url")
        try:
            document = await self._discovery.fetch(draft.discovery_url)
            return check_discovery(
                document, draft.discovery_url, draft.client_auth, strict_issuer=self._production
            )
        except (IdentityError, DiscoveryRefusedError) as refused:
            reason = refused.code if isinstance(refused, IdentityError) else refused.reason
            await self._admin.record(
                principal.subject, event, Outcome.FAILURE, reason, slug, None, f"key:{draft.key}"
            )
            raise DomainError(ErrorCode.DISCOVERY_REFUSED, "discovery_url") from refused

    def _check_issuer_unique(self, issuer: str, others: list[OrganisationProvider]) -> None:
        """Refuse an issuer the platform provider or another provider already has.

        Raises:
            DomainError: ``issuer_taken`` (field ``discovery_url``).
        """
        taken = {p.issuer.rstrip("/") for p in others}
        platform = self._platform_discovery_url()
        if platform:
            taken.add(issuer_of(platform).rstrip("/"))
        if issuer.rstrip("/") in taken:
            raise DomainError(ErrorCode.ISSUER_TAKEN, "discovery_url")

    async def _audit(
        self,
        tx: Transaction,
        principal: Principal,
        action: str,
        provider: OrganisationProvider,
        detail: str,
    ) -> None:
        """Record a change in the same transaction, at the organisation's level."""
        await tx.add_audit_event(
            AuditEvent(
                self._clock.now(),
                principal.subject,
                action,
                Outcome.SUCCESS,
                "",
                provider.organisation,
                None,
                detail,
            )
        )


def _everything() -> Scope:
    """The scope of every organisation; the service narrows to one organisation by slug."""
    return Scope(everything=True)


def _claim_of(claims: list[DomainClaim], claim_id: int) -> DomainClaim:
    """Return the provider's claim with ``claim_id``.

    Raises:
        DomainError: ``idp_domain_not_found`` when the provider has no such claim.
    """
    found = next((c for c in claims if c.id == claim_id), None)
    if found is None:
        raise DomainError(ErrorCode.IDP_DOMAIN_NOT_FOUND, "domain")
    return found


async def _provider_of(tx: Transaction, slug: str, key: str) -> OrganisationProvider:
    """Return the provider ``key`` of organisation ``slug``.

    Raises:
        DomainError: ``organisation_not_found`` or ``identity_provider_not_found`` (also
            when the provider belongs to another organisation: it does not exist there).
    """
    await organisation_by_slug(tx, slug)
    provider = await tx.get_identity_provider(key)
    if provider is None or provider.organisation != slug:
        raise DomainError(ErrorCode.IDENTITY_PROVIDER_NOT_FOUND)
    return provider
