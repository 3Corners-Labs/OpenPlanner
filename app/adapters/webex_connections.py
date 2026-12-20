"""The organisations' own Webex connections, sealed in one record each (ADR 0131 point 1).

One AES-256-GCM record per organisation in ``integration_credentials`` under ``webex:{organisation
id}`` (``webex_credential_name``), holding the Service App's client id, its client secret and
refresh token, and, when one was given, the Webex API host. The access tokens the connection is
given are kept under ``webex-tokens:{organisation id}`` (``webex_tokens_name``). Nothing of it is
readable in the portal: ``get`` returns ``WebexConnection``, which says only whether a secret is
set. ``credentials`` is for the adapters that sign in with it, outside the domain's views.

``move_plan`` and ``move`` are the expand step of ADR 0131 point 3: they copy the OAuth fields
of a ``webex_cc`` contact-center record, and the tokens they were given, into a new connection,
so the Service App keeps one set of tokens, and mark the record as moved, so a removed
connection is not made again at the next start.

The connection owns its last Service App check (``organisation_service_app_report``): a removal
or another Service App clears it, so the card never shows a verdict about a previous one.

A save drops the previous Service App's tokens before it writes; the move writes the
connection, then the tokens beside a connection of the same Service App, then the mark. A run
that stops half-way is finished by the next.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from app.adapters.contact_center_connections import (
    PREVIOUS_KEY,
    drop_previous,
    new_webhook_secret,
    secrets_of,
    tidied,
    write_secrets,
)
from app.adapters.db.credentials import Secrets
from app.adapters.db.record_names import (
    contact_center_credential_name,
    organisation_tokens_name,
    webex_credential_name,
    webex_tokens_name,
)
from app.domain.contact_center import ContactCenterKind
from app.domain.integration_check import (
    organisation_health_report,
    organisation_registrations_report,
    organisation_service_app_report,
)
from app.domain.webex_connection import MovePlan, WebexConnection, WebexConnectionChange
from app.domain.webhook_secrets import WebhookSecrets, rotated

API_VERSION_PATH = "/v1"
"""The path of the Webex API under a host: the form takes the host only (ADR 0032's shape)."""

OAUTH_FIELDS = ("client_id", "client_secret", "refresh_token")
"""The fields a ``webex_cc`` contact-center record holds that belong to the Service App."""

MOVED_MARK = "moved_to_webex"
"""Set on a contact-center record whose OAuth fields became the Webex connection (point 3)."""


@dataclass(frozen=True)
class WebexCredentials:
    """An organisation's Webex connection with its secrets, for the adapters that sign in.

    Attributes:
        client_id: The Service App's client id.
        client_secret: The client secret; ``""`` when none is stored.
        refresh_token: The refresh token; ``""`` when none is stored.
        api_base_url: The Webex API host; ``None`` uses the installation's.
        webhook_secret_at: When the webhook secret was made or last rotated; ``None`` without one.
        has_previous_webhook_secret: Whether the secret before the last rotation is still kept.
    """

    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)
    api_base_url: str | None = None
    webhook_secret_at: datetime | None = None
    has_previous_webhook_secret: bool = False

    @property
    def view(self) -> WebexConnection:
        """Return the connection as the domain sees it: whether each secret is set."""
        return WebexConnection(
            self.client_id,
            self.api_base_url,
            has_client_secret=bool(self.client_secret),
            has_refresh_token=bool(self.refresh_token),
            webhook_secret_at=self.webhook_secret_at,
            has_previous_webhook_secret=self.has_previous_webhook_secret,
        )


def api_base_of(host: str) -> str:
    """Return the Webex API base of a host the form took (``https://h`` → ``https://h/v1``)."""
    return f"{host.rstrip('/')}{API_VERSION_PATH}"


def oauth_url_of(webex_api_base: str) -> str:
    """Return the token endpoint of a Webex API base (``https://h/v1`` → ``…/v1/access_token``)."""
    return f"{webex_api_base}/access_token"


class CheckReports(Protocol):
    """Where the connection's last Service App check is kept (``ReportStore``)."""

    async def delete(self, name: str) -> None:
        """Delete the report ``name``, if there is one."""
        ...


def _text(record: dict[str, object], name: str) -> str:
    """Return a stored text field, or ``""`` for none or anything else."""
    value = record.get(name)
    return value if isinstance(value, str) else ""


class SealedWebexConnections:
    """``WebexConnections`` on the encrypted credential store.

    Args:
        store: The encrypted credential store (``CredentialStore``).
        reports: Where the connection's last check is kept (``ReportStore``).
    """

    def __init__(self, store: Secrets, reports: CheckReports) -> None:
        """Store the credential store and the report store."""
        self._store = store
        self._reports = reports

    async def get(self, organisation_id: int) -> WebexConnection | None:
        """Return the connection without its secrets, or ``None``."""
        credentials = await self.credentials(organisation_id)
        return credentials.view if credentials is not None else None

    async def credentials(self, organisation_id: int) -> WebexCredentials | None:
        """Return what an adapter needs to sign in for the organisation; for adapters only."""
        record = await self._store.get(webex_credential_name(organisation_id))
        if record is None:
            return None
        held = secrets_of(record)
        return WebexCredentials(
            _text(record, "client_id"),
            _text(record, "client_secret"),
            _text(record, "refresh_token"),
            _text(record, "api_base_url") or None,
            held.rotated_at if held is not None else None,
            held is not None and held.previous is not None,
        )

    async def webhook_secrets(self, organisation_id: int) -> WebhookSecrets | None:
        """Return the current and previous webhook secret of the Meetings address, or ``None``.

        ``None`` while the connection has none yet. For the webhook gate and the delivery test
        only (ADR 0131 point 7): never shown, and whether the previous one still counts is
        decided by the gate's clock (``app.domain.webhook_secrets``).
        """
        record = await self._store.get(webex_credential_name(organisation_id))
        return secrets_of(record) if record is not None else None

    async def ensure_webhook_secret(self, organisation_id: int, now: datetime) -> None:
        """Make the webhook secret of a connection that has none; a connection never gets two.

        Read and written where it is read (``update``), so two callers make one secret between
        them. Nothing happens without a connection.
        """

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            if record is None or secrets_of(record) is not None:
                return None
            write_secrets(record, WebhookSecrets(new_webhook_secret(), None, now))
            return record

        await self._store.update(webex_credential_name(organisation_id), apply, now)

    async def rotate_webhook_secret(self, organisation_id: int, now: datetime) -> None:
        """Replace the webhook secret; the one that was current keeps verifying for the overlap.

        As for a contact-center connection (ADR 0124 point 8): the secret that was current is
        kept, sealed, as the previous one, and the one before it is gone. A connection without
        a secret gets its first, with no previous. Nothing happens without a connection.
        """

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            if record is None:
                return None
            write_secrets(record, rotated(secrets_of(record), new_webhook_secret(), now))
            return record

        await self._store.update(webex_credential_name(organisation_id), apply, now)

    async def drop_expired_previous(
        self, organisation_ids: Sequence[int], now: datetime, overlap: timedelta
    ) -> int:
        """Remove the previous webhook secrets whose overlap has ended; return how many."""
        names = {webex_credential_name(i): i for i in organisation_ids}
        removed = 0
        for name, record in (await self._store.get_many(list(names))).items():
            removed += await drop_previous(
                self._store, name, record, secrets_of, PREVIOUS_KEY, now, overlap
            )
        return removed

    async def save(
        self, organisation_id: int, change: WebexConnectionChange, now: datetime
    ) -> None:
        """Store the connection; a ``None`` secret keeps the stored one.

        A changed client id or API host is another Service App: the access tokens the previous
        one was given and its last check are deleted first, so none of them is ever used on its
        behalf, and a save that stops before the write leaves nothing of the previous one. The
        tokens are deleted again after the write: a start-up move that copied the previous app's
        tokens in between (``move``) leaves none behind.
        """
        stored = await self.get(organisation_id)
        moves = stored is not None and change.moves(stored)
        if moves:
            await self._forget(organisation_id)

        def apply(stored: dict[str, object] | None) -> dict[str, object]:
            record = tidied(dict(stored or {}), now)
            new_app = (record.get("client_id"), record.get("api_base_url")) != (
                change.client_id,
                change.api_base_url,
            )
            record["client_id"] = change.client_id
            if change.api_base_url is None:
                record.pop("api_base_url", None)
            else:
                record["api_base_url"] = change.api_base_url
            if change.client_secret is not None:
                record["client_secret"] = change.client_secret
            if change.refresh_token is not None:
                record["refresh_token"] = change.refresh_token
            if new_app or secrets_of(record) is None:
                # A new connection gets its webhook secret at once; another Service App or host
                # gets a new one with no previous: an overlap is for a rotation, not for a move,
                # and what the old Webex organisation holds must stop verifying.
                write_secrets(record, WebhookSecrets(new_webhook_secret(), None, now))
            return record

        await self._store.update(webex_credential_name(organisation_id), apply, now)
        if moves:
            await self._store.delete(webex_tokens_name(organisation_id))

    async def delete(self, organisation_id: int) -> None:
        """Remove the connection, its secrets, the access tokens it was given and its last check."""
        await self._forget(organisation_id)
        await self._store.delete(webex_credential_name(organisation_id))

    async def _forget(self, organisation_id: int) -> None:
        """Delete what the connection's Service App was given: its tokens and its last checks."""
        await self._store.delete(webex_tokens_name(organisation_id))
        for name in (
            organisation_service_app_report(organisation_id),
            organisation_registrations_report(organisation_id),
            organisation_health_report(organisation_id),
        ):
            await self._reports.delete(name)

    async def move_plan(self, organisation_id: int) -> MovePlan:
        """Return what the start-up move does for the organisation's contact-center record."""
        source = await self._store.get(contact_center_credential_name(organisation_id))
        if not _movable(source):
            return MovePlan.NOTHING
        return MovePlan.MAKE if await self.get(organisation_id) is None else MovePlan.MARK

    async def move(self, organisation_id: int, plan: MovePlan, now: datetime) -> None:
        """Carry out ``plan`` for a ``webex_cc`` contact-center record (ADR 0131 point 3).

        For ``MAKE`` the OAuth fields become the connection, never over one. Then, for both
        plans, the tokens the record was given come along, so the Service App is not signed in
        a second time, but only beside a connection of that same Service App: one saved in the
        portal meanwhile with another client or host never gets them: the connection is read
        again after the copy, and the copy deleted when a save changed it in between (``save``
        deletes them after its own write too, so either order leaves none). The mark comes
        last. Each step writes only what is missing, so a run that stops half-way is finished by
        the next.
        The record keeps its copy (minor N).
        """
        name = contact_center_credential_name(organisation_id)
        source = await self._store.get(name)
        if plan is MovePlan.NOTHING or source is None:
            return
        if plan is MovePlan.MAKE:
            copied: dict[str, object] = {
                field: _text(source, field) for field in OAUTH_FIELDS if _text(source, field)
            }
            await self._store.update(webex_credential_name(organisation_id), _only_new(copied), now)
        tokens = await self._store.get(organisation_tokens_name(organisation_id))
        if tokens is not None and _same_app(await self.get(organisation_id), source):
            await self._store.update(
                webex_tokens_name(organisation_id), _only_new(dict(tokens)), now
            )
            if not _same_app(await self.get(organisation_id), source):
                await self._store.delete(webex_tokens_name(organisation_id))
        await self._store.update(name, _marked, now)


def _same_app(connection: WebexConnection | None, source: dict[str, object]) -> bool:
    """Whether ``connection`` is the contact-center record's Service App, at the default host."""
    return (
        connection is not None
        and connection.api_base_url is None
        and connection.client_id == _text(source, "client_id")
    )


def _movable(source: dict[str, object] | None) -> bool:
    """Whether a contact-center record is a ``webex_cc`` one with a client id, not moved yet."""
    return (
        source is not None
        and source.get("kind") == ContactCenterKind.WEBEX_CC.value
        and bool(_text(source, "client_id"))
        and not source.get(MOVED_MARK)
    )


def _only_new(
    value: dict[str, object],
) -> Callable[[dict[str, object] | None], dict[str, object] | None]:
    """Return an update that writes ``value`` where nothing is stored, and leaves a record alone."""
    return lambda stored: None if stored is not None else value


def _marked(stored: dict[str, object] | None) -> dict[str, object] | None:
    """Mark a contact-center record as moved; a record that went in the meantime stays gone."""
    return None if stored is None else {**stored, MOVED_MARK: True}
