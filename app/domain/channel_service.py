"""Channel settings use cases: an organisation's SMTP server and SMS gateway (ADR 0022).

Every operation needs ``integrations.manage`` on the organisation (superuser only, HANDOVER
§6), asks ``AdminService.authorize`` first and records an audit event in the same transaction
with the names of what changed, never the values (ADR 0008).

    overview        integrations.manage   stored settings, whether a secret is set
    plaintext_relays integrations.manage  organisations with SMTP without TLS (ADR 0091)
    save / remove   integrations.manage   change or remove one channel
    send_test_email integrations.manage   one email through the server the worker would use
    check_sender_domain integrations.manage   SPF, DKIM and DMARC of the sender in effect (ADR 0073)
"""

from collections.abc import Callable
from dataclasses import dataclass, fields

from app.domain.admin import AdminService, record_change, require
from app.domain.alert_farewell import Farewell, Held
from app.domain.alerts import mail_targets
from app.domain.authorization import Permission, Principal, scope_for
from app.domain.channel_settings import (
    CONFIGURABLE_CHANNELS,
    ChannelConfig,
    ChannelSettings,
    SmtpSettings,
    check_smtp_transport,
    require_secret,
    validate_secret,
    validate_test_recipient,
)
from app.domain.channels import ChannelKind
from app.domain.errors import DomainError, ErrorCode
from app.domain.mail_domain import DomainReport, check_domain, sender_target
from app.domain.organisations import organisation_by_slug
from app.domain.ports import (
    Clock,
    IntegrationError,
    MailDomainResolver,
    OutboundMessage,
    SenderDirectory,
    Transaction,
    UnitOfWork,
)
from app.domain.protection_watch import ALERT_MAIL, weakened
from app.domain.scheduling import Organisation

AUDIT_PREFIX = {ChannelKind.EMAIL: "smtp", ChannelKind.SMS: "sms"}
"""Audit details read ``smtp.host,smtp.password`` or ``sms.remove``."""


@dataclass(frozen=True)
class ChannelOverview:
    """An organisation with its configured channels (``None`` where not configured)."""

    organisation: Organisation
    channels: dict[ChannelKind, ChannelSettings | None]


class ChannelSettingsService:
    """Application service for an organisation's message channels.

    Args:
        uow: Opens database transactions.
        clock: Current time, for ``updated_at`` and audit events.
        admin: Authorises changes and audits refusals.
        senders: The senders the worker uses, for test emails; ``None`` has nothing to test.
        resolver: Looks up DNS records for the sender domain check (ADR 0073); ``None`` has
            nothing to check.
        fallback_sender: Returns the installation's fallback ``From`` (``SMTP_HOST`` /
            ``MAIL_FROM``) or ``None``, read at each check so portal changes apply live.
        production: Whether this is a production installation (mail without TLS is refused).
        plaintext_relay_allowed: ``SMTP_PLAINTEXT_RELAY_ALLOWED``, the host's recorded
            exception for a relay without TLS (ADR 0091).
        farewell: Tells who gets alerts through the mail server that it changes (ADR 0162);
            read at each change.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        admin: AdminService,
        senders: SenderDirectory | None = None,
        resolver: MailDomainResolver | None = None,
        fallback_sender: Callable[[], str | None] | None = None,
        *,
        production: bool = False,
        plaintext_relay_allowed: bool = False,
        farewell: Callable[[], Farewell | None] = lambda: None,
    ) -> None:
        """Store the collaborators."""
        self._production = production
        self._plaintext_allowed = plaintext_relay_allowed
        self._uow = uow
        self._clock = clock
        self._admin = admin
        self._senders = senders
        self._resolver = resolver
        self._fallback_sender = fallback_sender
        self._farewell = farewell

    async def plaintext_relays(self, principal: Principal) -> list[str]:
        """Return the slugs of organisations whose stored SMTP server runs without TLS.

        Only in production and without the host's exception; empty otherwise. System status
        shows these as an error, because the first release of ADR 0091 lets them keep sending
        (upgrade path) and a later one refuses them.
        """
        if not self._production or self._plaintext_allowed:
            return []
        found: list[str] = []
        async with self._uow.read() as tx:
            for organisation in await tx.list_organisations(
                scope_for(principal, Permission.INTEGRATIONS_MANAGE)
            ):
                for stored in await tx.get_channel_settings(organisation.id):
                    if isinstance(stored.config, SmtpSettings) and stored.config.plaintext:
                        found.append(organisation.slug)
        return found

    async def overview(self, principal: Principal, slug: str) -> ChannelOverview:
        """Return the organisation's channel settings.

        Raises:
            DomainError: ``not_permitted`` or ``organisation_not_found``.
        """
        await self._authorize(principal, slug)
        async with self._uow.read() as tx:
            organisation = await organisation_by_slug(tx, slug)
            stored = {s.channel: s for s in await tx.get_channel_settings(organisation.id)}
        return ChannelOverview(
            organisation, {channel: stored.get(channel) for channel in CONFIGURABLE_CHANNELS}
        )

    async def save(
        self, principal: Principal, slug: str, config: ChannelConfig, secret: str | None
    ) -> list[str]:
        """Store the channel's settings; return the names of what changed.

        ``secret=None`` keeps the stored secret, but only for the same server and provider
        (``secret_binding``): a password or API key is never sent to a host it was not entered
        for (ADR 0028). A channel that needs a secret (SMTP with a username, every SMS
        gateway) cannot be saved without one.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or
                ``invalid_configuration`` (``smtp_credential`` / ``sms_api_key`` for an invalid
                secret, ``smtp_credential_missing`` / ``sms_api_key_missing`` for a missing one).
        """
        if secret is not None:
            validate_secret(secret, config.channel)
        if isinstance(config, SmtpSettings):
            check_smtp_transport(
                config, production=self._production, plaintext_allowed=self._plaintext_allowed
            )
        await self._authorize(principal, slug)
        held = await self._hold(slug, config.channel)
        async with self._uow.locked() as tx:
            organisation = await organisation_by_slug(tx, slug)
            current = next(
                (
                    s
                    for s in await tx.get_channel_settings(organisation.id)
                    if s.channel is config.channel
                ),
                None,
            )
            keeps_secret = (
                current is not None
                and current.secret_set
                and current.config.secret_binding == config.secret_binding
            )
            require_secret(config, given=secret is not None, kept=keeps_secret)
            changed = [
                f.name
                for f in fields(config)
                if current is None or getattr(current.config, f.name) != getattr(config, f.name)
            ]
            if secret is not None:
                changed.append("secret")
            if changed:
                await tx.save_channel_settings(organisation.id, config, secret, self._clock.now())
                prefix = AUDIT_PREFIX[config.channel]
                await self._audit(tx, principal, slug, ",".join(f"{prefix}.{n}" for n in changed))
                await self._warn(tx, principal, organisation, config.channel, "changed")
        if changed:
            await self._tell(held, slug)
        return changed

    async def remove(self, principal: Principal, slug: str, channel: ChannelKind) -> None:
        """Remove the channel's settings and secret; messages on it then fail visibly.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or
                ``channel_not_configured``.
        """
        await self._authorize(principal, slug)
        held = await self._hold(slug, channel)
        async with self._uow.locked() as tx:
            organisation = await organisation_by_slug(tx, slug)
            if not await tx.delete_channel_settings(organisation.id, channel):
                raise DomainError(ErrorCode.CHANNEL_NOT_CONFIGURED)
            await self._audit(tx, principal, slug, f"{AUDIT_PREFIX[channel]}.remove")
            await self._warn(tx, principal, organisation, channel, "removed")
        await self._tell(held, slug)

    async def _hold(self, slug: str, channel: ChannelKind) -> list[Held]:
        """Return who gets alerts through the mail server as it is before the change."""
        farewell = self._farewell()
        if farewell is None or channel is not ChannelKind.EMAIL:
            return []
        async with self._uow.read() as tx:
            organisation = await organisation_by_slug(tx, slug)
        return await farewell.hold_mail(organisation.id)

    async def _tell(self, held: list[Held], slug: str) -> None:
        """Send them a last message by the old route."""
        if held and (farewell := self._farewell()) is not None:
            await farewell.tell(held, slug, ALERT_MAIL)

    async def _warn(
        self,
        tx: Transaction,
        principal: Principal,
        organisation: Organisation,
        channel: ChannelKind,
        change: str,
    ) -> None:
        """Raise the signal when alerts of the organisation travel by this mail server."""
        if channel is ChannelKind.EMAIL and await mail_targets(tx, organisation.id):
            what = f"mail_server.{change}"
            await tx.add_audit_event(
                weakened(self._clock.now(), principal.subject, ALERT_MAIL, what, organisation.slug)
            )

    async def send_test_email(
        self, principal: Principal, slug: str, recipient: str, subject: str, text: str
    ) -> str | None:
        """Send one email to ``recipient`` exactly as the worker would for this organisation.

        Uses the organisation's own SMTP server, else the installation's fallback. The audit
        event names the outcome (``smtp.test.ok`` or ``smtp.test.<code>``), never the address.

        Returns:
            ``None`` when the server accepted the message, else the failure code of the
            sender (``unauthorized``, ``unreachable``, ``tls_failed``, …).

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found``, ``invalid_configuration``
                (``test_recipient``) or ``channel_not_configured`` (no mail server at all).
        """
        validate_test_recipient(recipient)
        await self._authorize(principal, slug)
        async with self._uow.read() as tx:
            organisation = await organisation_by_slug(tx, slug)
        sender = (
            await self._senders.sender(organisation.id, ChannelKind.EMAIL)
            if self._senders is not None
            else None
        )
        if sender is None:
            raise DomainError(ErrorCode.CHANNEL_NOT_CONFIGURED)
        message = OutboundMessage(ChannelKind.EMAIL, recipient, subject, text)
        try:
            await sender.send(message)
        except IntegrationError as error:
            failure: str | None = error.code
        else:
            failure = None
        async with self._uow.locked() as tx:
            await self._audit(tx, principal, slug, f"smtp.test.{failure or 'ok'}")
        return failure

    async def check_sender_domain(self, principal: Principal, slug: str) -> DomainReport:
        """Look up SPF, DKIM and DMARC of the sender domain in effect (ADR 0073).

        The organisation's own SMTP settings give the domain and the DKIM selector; without
        them the installation's fallback sender gives the domain and DKIM stays unchecked. The
        audit event names the finding (``smtp.domain_check.<verdict>``), not the records.

        Raises:
            DomainError: ``not_permitted``, ``organisation_not_found`` or
                ``channel_not_configured`` (no sender at all, or nothing to resolve with).
        """
        await self._authorize(principal, slug)
        async with self._uow.read() as tx:
            organisation = await organisation_by_slug(tx, slug)
            stored = next(
                (
                    s.config
                    for s in await tx.get_channel_settings(organisation.id)
                    if isinstance(s.config, SmtpSettings)
                ),
                None,
            )
        fallback = self._fallback_sender() if self._fallback_sender else None
        if stored is not None:
            address, selector = stored.sender_address, stored.dkim_selector
        elif fallback:
            address, selector = fallback, None
        else:
            raise DomainError(ErrorCode.CHANNEL_NOT_CONFIGURED)
        if self._resolver is None:
            raise DomainError(ErrorCode.CHANNEL_NOT_CONFIGURED)
        target = sender_target(address, selector)
        if target is None:
            raise DomainError(ErrorCode.CHANNEL_NOT_CONFIGURED)
        report = await check_domain(self._resolver, target[0], target[1] or None)
        async with self._uow.locked() as tx:
            await self._audit(tx, principal, slug, f"smtp.domain_check.{report.finding}")
        return report

    async def _authorize(self, principal: Principal, slug: str) -> None:
        """Raise ``not_permitted`` unless the matrix grants ``integrations.manage``."""
        require(
            await self._admin.authorize(
                principal, Permission.INTEGRATIONS_MANAGE, organisation_slug=slug
            )
        )

    async def _audit(self, tx: Transaction, principal: Principal, slug: str, detail: str) -> None:
        """Record a channel change of organisation ``slug``."""
        await record_change(
            tx, self._clock.now(), principal, Permission.INTEGRATIONS_MANAGE, slug, None, detail
        )
