"""The organisations' contact-center connections, sealed in one record each (ADR 0032 point 9).

One AES-256-GCM record per organisation in ``integration_credentials`` under
``contact-center:{organisation id}`` (``contact_center_credential_name``), holding the kind,
the API host, the client id and the webhook secret this module generates, and the networks the
platform's webhooks may come from (``allowed_networks``, not secret, ADR 0124 point 3; a record
without the field reads as an empty list, so records made before it keep working; a field that
cannot be read reads as an unreadable list, never as an empty one) and whether the address
handles its events (``inbound_enabled``, the pause of ADR 0124 point 9; a record without the
field reads as on, and only a stored ``False`` pauses). Nothing of it is readable in the portal:
``get`` returns ``OrganisationConnection``, which holds no secret.

The record holds no OAuth secret of its own: a ``webex_cc`` connection signs in with the
organisation's Webex connection (ADR 0131 point 3, contracted in step 6). Records written by
earlier versions may still hold a ``client_secret`` and a ``refresh_token``; nothing reads them
and ``drop_oauth_copy`` deletes them, with the access tokens given to them.
``webhook_secret`` and ``webhook_secrets`` are for the webhook route and the dispatcher only,
outside the domain's views.

A rotated webhook secret leaves the one before it in the same sealed record
(``previous_webhook_secret``, ADR 0124 point 8), sealed like the current one; the time of the
rotation is ``webhook_secret_at``. Whether it still verifies is decided by the clock at each call
(``app.domain.webhook_secrets``); here it is only *removed*: at any write of the record once no
setting could keep it (``lapsed``), and by ``drop_expired_previous`` for the periodic sweep, which
knows the live overlap.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.adapters.db.credentials import Secrets
from app.adapters.db.record_names import contact_center_credential_name, organisation_tokens_name
from app.adapters.webhook_secret_record import (
    INBOUND_KEY,
    PREVIOUS_KEY,
    drop_previous,
    inbound_of,
    new_webhook_secret,
    rotate_secret,
    secrets_of,
    tidied_webhook_secret,
    time_of,
)
from app.domain.contact_center import (
    ConnectionChange,
    ContactCenterKind,
    OrganisationConnection,
    Registration,
)
from app.domain.networks import NetworkList
from app.domain.source_networks import read_stored_networks
from app.domain.webhook_secrets import OVERLAP_MAX, WebhookSecrets, rotated, settled

MESSAGE_KEY = "message_secret"
MESSAGE_PREVIOUS_KEY = "previous_message_secret"
MESSAGE_AT_KEY = "message_secret_at"
"""The fields of the secret of the address that receives a conversation's messages (ADR 0124 point
15): the current secret, the one before its last replacement and when the current one was made.
It is the platform's own secret for that address (the administrator pastes it into the console),
shown once when it is made; the webhook secret of the subscription never leaves the server."""


def _registration_of(value: object) -> Registration | None:
    """Return a stored registration state, or ``None`` for none or one that does not parse."""
    try:
        return Registration(value) if isinstance(value, str) else None
    except ValueError:
        return None


def message_secrets_of(record: dict[str, object]) -> WebhookSecrets | None:
    """Return the secrets of the message address a sealed record holds, or ``None`` without one."""
    current, previous = record.get(MESSAGE_KEY), record.get(MESSAGE_PREVIOUS_KEY)
    if not isinstance(current, str) or not current:
        return None
    return WebhookSecrets(
        current,
        previous if isinstance(previous, str) and previous else None,
        time_of(record.get(MESSAGE_AT_KEY)),
    )


def _tidied(record: dict[str, object], now: datetime) -> dict[str, object]:
    """Drop a previous secret that no setting could keep alive any more, at a write."""
    tidied_webhook_secret(record, now)
    messages = message_secrets_of(record)
    if messages is not None and messages.previous is not None:
        if settled(messages, now, OVERLAP_MAX).previous is None:
            record.pop(MESSAGE_PREVIOUS_KEY, None)
    return record


COPIED_FIELDS = ("client_secret", "refresh_token")
"""The OAuth fields that earlier versions kept in a ``webex_cc`` record (ADR 0131 point 3)."""


def _holds_copy(record: dict[str, object]) -> bool:
    """Whether a record is a ``webex_cc`` one that still holds a field of the OAuth copy."""
    return record.get("kind") == ContactCenterKind.WEBEX_CC.value and any(
        record.get(name) for name in COPIED_FIELDS
    )


@dataclass(frozen=True)
class ConnectionCredentials:
    """An organisation's connection as its dispatcher reads it: where it is and which client.

    Attributes:
        kind: The platform.
        api_base_url: The platform's API host.
        client_id: The OAuth client id: the one of the organisation's Webex connection.
    """

    kind: ContactCenterKind
    api_base_url: str
    client_id: str


class SealedConnections:
    """``ContactCenterConnections`` on the encrypted credential store.

    Args:
        store: The encrypted credential store (``CredentialStore``).
    """

    def __init__(self, store: Secrets) -> None:
        """Store the credential store."""
        self._store = store

    async def _record(self, organisation_id: int) -> dict[str, object] | None:
        """Return the organisation's stored record, or ``None``."""
        return await self._store.get(contact_center_credential_name(organisation_id))

    async def get(self, organisation_id: int) -> OrganisationConnection | None:
        """Return the connection without its secrets, or ``None``."""
        record = await self._record(organisation_id)
        if record is None:
            return None
        message_made = time_of(record.get(MESSAGE_AT_KEY))
        networks = (
            read_stored_networks(record["allowed_networks"])
            if "allowed_networks" in record
            else NetworkList()
        )
        return OrganisationConnection(
            ContactCenterKind(str(record["kind"])),
            str(record["api_base_url"]),
            str(record["client_id"]),
            webhook_secret_at=time_of(record.get("webhook_secret_at")),
            has_previous_webhook_secret=bool(record.get(PREVIOUS_KEY)),
            allowed_networks=networks,
            inbound_enabled=inbound_of(record),
            registration=_registration_of(record.get("registration")),
            message_secret_at=message_made,
            has_previous_message_secret=bool(record.get(MESSAGE_PREVIOUS_KEY)),
        )

    async def paused(self, organisation_ids: Sequence[int]) -> dict[int, ContactCenterKind]:
        """Return the organisations among ``organisation_ids`` whose address is paused.

        One query for all their records; only a stored ``False`` pauses, as in ``get``.
        """
        names = {contact_center_credential_name(i): i for i in organisation_ids}
        records = await self._store.get_many(list(names))
        return {
            names[name]: ContactCenterKind(str(record["kind"]))
            for name, record in records.items()
            if not inbound_of(record)
        }

    async def _change(
        self,
        organisation_id: int,
        change: Callable[[dict[str, object] | None], dict[str, object] | None],
        now: datetime,
    ) -> bool:
        """Change the organisation's record where it is read: one locked transaction.

        Every writer of the record goes through here, so a write of one field (the pause, the
        registration, a rotation) is never overwritten by another that read the record earlier.
        """
        name = contact_center_credential_name(organisation_id)
        return await self._store.update(name, change, now)

    async def save(self, organisation_id: int, change: ConnectionChange, now: datetime) -> None:
        """Store the connection; ``None`` allowed networks keep the stored list.

        A new connection gets its webhook secret at once, so its address works from the start;
        a changed API host or client id gets a new one, so a subscription the previous tenant
        still holds no longer verifies (CC-4d), and with it go the previous secret and the stored
        registration outcome, in the same write: an overlap is for a rotation, not for a move, and
        what a registration left at the old tenant says nothing about the new one. Changing the
        allowed networks alone touches neither the secret nor anything else of the record. The
        message secret (ADR 0124 point 15) is kept on a move on purpose: the console holds it, and
        the new tenant is told the address and the secret again by the administrator.
        """

        def apply(stored: dict[str, object] | None) -> dict[str, object]:
            record = _tidied(dict(stored or {}), now)
            moved = (record.get("api_base_url"), record.get("client_id")) != (
                change.api_base_url,
                change.client_id,
            )
            record |= {
                "kind": change.kind.value,
                "api_base_url": change.api_base_url,
                "client_id": change.client_id,
            }
            if change.allowed_networks is not None:
                record["allowed_networks"] = list(change.allowed_networks)
            if moved:
                record.pop("registration", None)
            if moved or not record.get("webhook_secret"):
                made = {
                    "webhook_secret": new_webhook_secret(),
                    "webhook_secret_at": now.isoformat(),
                }
                record |= made
                record.pop(PREVIOUS_KEY, None)
            return record

        await self._change(organisation_id, apply, now)

    async def set_inbound_enabled(self, organisation_id: int, enabled: bool, now: datetime) -> None:
        """Pause or resume the address (ADR 0124 point 9): that one field, nothing else.

        Read and written in one locked transaction (``_change``). Nothing happens for an
        organisation whose record went away in the meantime, as for ``rotate_webhook_secret``.
        """

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            if record is None:
                return None
            _tidied(record, now)
            record[INBOUND_KEY] = enabled
            return record

        await self._change(organisation_id, apply, now)

    async def set_registration(
        self, organisation_id: int, state: Registration | None, now: datetime
    ) -> None:
        """Remember what the last registration came to; ``None`` forgets it (ADR 0124 point 8).

        Only that field changes, read and written in one locked transaction (``_change``), so a
        rotation that happened in between is never overwritten. Nothing happens for an
        organisation whose record went away.
        """

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            if record is None:
                return None
            _tidied(record, now)
            if state is None:
                record.pop("registration", None)
            else:
                record["registration"] = state.value
            return record

        await self._change(organisation_id, apply, now)

    async def rotate_webhook_secret(self, organisation_id: int, now: datetime) -> None:
        """Replace the webhook secret of an existing connection; nothing without one.

        The secret that was current is kept, sealed, as the previous one (ADR 0124 point 8); the
        previous one from before it is gone, whatever was left of its overlap. Read and written in
        one locked transaction (``_change``).
        """

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            return rotate_secret(record, now) if record is not None else None

        await self._change(organisation_id, apply, now)

    async def make_message_secret(self, organisation_id: int, now: datetime) -> str | None:
        """Make the secret of the message address and return it; ``None`` without a connection.

        The one time the value leaves the store: the caller shows it once and keeps nothing. A
        secret that was current becomes the previous one for the overlap, as for the webhook
        secret (ADR 0124 points 8 and 15). Read and written in one locked transaction.
        """
        made: list[str] = []

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            if record is None:
                return None
            new = new_webhook_secret()
            held = rotated(message_secrets_of(record), new, now)
            record[MESSAGE_KEY] = held.current
            record[MESSAGE_AT_KEY] = now.isoformat()
            if held.previous is None:
                record.pop(MESSAGE_PREVIOUS_KEY, None)
            else:
                record[MESSAGE_PREVIOUS_KEY] = held.previous
            made.append(new)
            return record

        await self._change(organisation_id, apply, now)
        return made[0] if made else None

    async def drop_expired_previous(
        self, organisation_ids: Sequence[int], now: datetime, overlap: timedelta
    ) -> int:
        """Remove the previous secrets whose overlap has ended at ``now``; return how many.

        For the periodic sweep, which knows the live overlap. One read to find the records that
        hold a previous secret, then each one is changed where it is read (``_change``), so a
        rotation that happens meanwhile is not overwritten.
        """
        names = {contact_center_credential_name(i): i for i in organisation_ids}
        removed = 0
        for name, record in (await self._store.get_many(list(names))).items():
            for read, key in (
                (secrets_of, PREVIOUS_KEY),
                (message_secrets_of, MESSAGE_PREVIOUS_KEY),
            ):
                removed += await drop_previous(self._store, name, record, read, key, now, overlap)
        return removed

    async def delete(self, organisation_id: int) -> None:
        """Remove the organisation's connection, its secrets and the access tokens it was given."""
        await self._store.delete(contact_center_credential_name(organisation_id))
        await self._store.delete(organisation_tokens_name(organisation_id))

    async def has_oauth_copy(self, organisation_id: int) -> bool:
        """Whether a ``webex_cc`` record still holds a client secret or a refresh token."""
        record = await self._record(organisation_id)
        return record is not None and _holds_copy(record)

    async def drop_oauth_copy(self, organisation_id: int, now: datetime) -> None:
        """Delete a ``webex_cc`` record's client secret and refresh token, and its old tokens.

        The access tokens come first: a run that stops in between is finished by the next, which
        still finds the fields. Every other field of the record stays, and another kind's record
        is left alone.
        """
        record = await self._record(organisation_id)
        if record is None or not _holds_copy(record):
            return
        await self._store.delete(organisation_tokens_name(organisation_id))

        def apply(stored: dict[str, object] | None) -> dict[str, object] | None:
            if stored is None or not _holds_copy(stored):
                return None
            return {k: v for k, v in stored.items() if k not in COPIED_FIELDS}

        await self._change(organisation_id, apply, now)

    async def credentials(self, organisation_id: int) -> ConnectionCredentials | None:
        """Return what the dispatcher needs to act for the organisation; for the adapter only."""
        record = await self._record(organisation_id)
        if record is None:
            return None
        return ConnectionCredentials(
            ContactCenterKind(str(record["kind"])),
            str(record["api_base_url"]),
            str(record["client_id"]),
        )

    async def webhook_secret(self, organisation_id: int, kind: ContactCenterKind) -> str | None:
        """Return the webhook secret when the organisation is connected to ``kind``; else ``None``.

        For the webhook route only (ADR 0032 point 10); never shown in the portal.
        """
        record = await self._record(organisation_id)
        if record is None or record.get("kind") != kind.value:
            return None
        secret = record.get("webhook_secret")
        return secret if isinstance(secret, str) and secret else None

    async def message_secrets(
        self, organisation_id: int, kind: ContactCenterKind
    ) -> WebhookSecrets | None:
        """Return the current and previous secret of the message address, or ``None``.

        ``None`` unless the organisation is connected to ``kind`` and has made one. For the
        webhook gate only (ADR 0124 point 15); never shown again.
        """
        record = await self._record(organisation_id)
        if record is None or record.get("kind") != kind.value:
            return None
        return message_secrets_of(record)

    async def webhook_secrets(
        self, organisation_id: int, kind: ContactCenterKind
    ) -> WebhookSecrets | None:
        """Return the current and the previous webhook secret with the time of the rotation.

        ``None`` unless the organisation is connected to ``kind`` with a secret. For the webhook
        gate only (ADR 0124 point 8): whether the previous one still counts is decided there.
        """
        record = await self._record(organisation_id)
        if record is None or record.get("kind") != kind.value:
            return None
        return secrets_of(record)
