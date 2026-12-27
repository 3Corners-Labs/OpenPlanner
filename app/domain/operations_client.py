"""The operations client: the machine account of who runs the installation (ADR 0159).

The host declares it in the environment, so a fresh installation has a client before anyone
logged in to the portal. It belongs to no organisation, holds the two operations scopes only
(``OPERATIONS_SCOPES``: no team, no figures, no configuration) and works from the networks the
host names. Like every client it is a row with the SHA-256 of its secret.

    start of web ─► declare(Declaration or None)
                      no secret            ─► the client is removed
                      new                  ─► registered; *API on* is switched on if never saved
                      other secret, networks or scopes ─► stored, its tokens revoked
                      the same             ─► nothing

The superuser can switch it off in the portal; a restart leaves that as it is.
"""

import re
from dataclasses import dataclass, field, replace
from datetime import timedelta

from app.domain.api_clients import (
    MAX_NETWORKS,
    OPERATIONS_CLIENT_ID,
    SECRET_LIFETIME_DAYS,
    SECRET_PREFIX,
    ApiClient,
    ApiSettings,
    credential_hash,
    credential_matches,
)
from app.domain.audit import HOST_ACTOR_PREFIX, AuditEvent, Outcome
from app.domain.authorization import OPERATIONS_SCOPES, Permission
from app.domain.errors import DomainError
from app.domain.networks import networks_of, together_let_a_family_in
from app.domain.ports import Clock, Transaction, UnitOfWork

NAME = "Operations client"
"""The client's label in the portal; the page explains it in the reader's language."""

SECRET_LIFETIME = timedelta(days=max(SECRET_LIFETIME_DAYS))
"""How long a declared secret issues tokens, from the start that first saw it."""

_SECRET = re.compile(rf"{SECRET_PREFIX}[A-Za-z0-9_-]{{43,200}}")
"""The prefix scanners recognise and at least 256 bits in URL-safe base64."""


@dataclass(frozen=True)
class Declaration:
    """The operations client as the host declares it, checked.

    Attributes:
        secret: The client's secret.
        networks: The networks it may work from, canonical; never empty and never every address.
    """

    secret: str = field(repr=False)
    networks: tuple[str, ...]


def declaration_of(secret: str, networks: str) -> Declaration:
    """Return the declaration in the two environment values.

    Raises:
        ValueError: With what is wrong, for the operator; never with a value.
    """
    if _SECRET.fullmatch(secret) is None:
        raise ValueError(
            "OPERATIONS_CLIENT_SECRET must be ops_ and 43 to 200 letters, digits, - or _"
        )
    try:
        found = networks_of(networks, maximum=MAX_NETWORKS)
    except DomainError:
        found = ()
    if not found or together_let_a_family_in(found):
        raise ValueError(
            "OPERATIONS_CLIENT_NETWORKS must name the networks the client works from, and not "
            "every address"
        )
    return Declaration(secret, found)


class OperationsClient:
    """Keeps the operations client equal to what the host declares.

    Args:
        uow: Opens database transactions.
        clock: Current time.
    """

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock

    async def declare(self, declared: Declaration | None) -> str | None:
        """Make the stored client what the host declares; return what changed, if anything.

        Args:
            declared: What the environment says; ``None`` for an installation without the client.

        Returns:
            ``client.create``, ``client.delete``, the changed fields, or ``None``.
        """
        async with self._uow.locked() as tx:
            current = await tx.get_api_client(OPERATIONS_CLIENT_ID)
            if declared is None:
                if current is None:
                    return None
                await tx.delete_api_client(OPERATIONS_CLIENT_ID)
                return await self._audited(tx, "client.delete")
            if current is None:
                await self._register(tx, declared)
                return await self._audited(tx, "client.create")
            return await self._update(tx, current, declared)

    async def _register(self, tx: Transaction, declared: Declaration) -> None:
        """Store the client, and switch the API on where nobody ever decided about it."""
        now = self._clock.now()
        await tx.add_api_client(
            ApiClient(
                id=None,
                client_id=OPERATIONS_CLIENT_ID,
                name=NAME,
                organisation=None,
                groups=frozenset(),
                scopes=OPERATIONS_SCOPES,
                networks=declared.networks,
                enabled=True,
                secret_hash=credential_hash(declared.secret),
                secret_expires_at=now + SECRET_LIFETIME,
                created_at=now,
            )
        )
        if (await tx.get_api_settings()).updated_at is None:
            await tx.save_api_settings(ApiSettings(enabled=True, updated_at=now))
            await self._audited(tx, "api.enabled", about_client=False)

    async def _update(
        self, tx: Transaction, current: ApiClient, declared: Declaration
    ) -> str | None:
        """Store what differs from the declaration and revoke the tokens; never the switch."""
        updated = replace(current, networks=declared.networks, scopes=OPERATIONS_SCOPES)
        changed = [
            name
            for name in ("networks", "scopes")
            if getattr(current, name) != getattr(updated, name)
        ]
        if not credential_matches(declared.secret, current.secret_hash):
            changed.append("client.rotate")
            updated = replace(
                updated,
                secret_hash=credential_hash(declared.secret),
                secret_expires_at=self._clock.now() + SECRET_LIFETIME,
            )
        if not changed:
            return None
        await tx.save_api_client(updated)
        await tx.revoke_access_tokens(OPERATIONS_CLIENT_ID)
        return await self._audited(tx, ",".join(changed))

    async def _audited(self, tx: Transaction, detail: str, *, about_client: bool = True) -> str:
        """Record the host's change as the portal records the superuser's; return ``detail``."""
        await tx.add_audit_event(
            AuditEvent(
                self._clock.now(),
                HOST_ACTOR_PREFIX,
                Permission.API_CLIENTS_MANAGE.value,
                Outcome.SUCCESS,
                detail=f"{detail},{OPERATIONS_CLIENT_ID}" if about_client else detail,
            )
        )
        return detail
