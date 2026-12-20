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

The record also holds the secret and the pause of the connection's webhook address (point 7),
in the fields of ``app.adapters.webhook_secret_record`` (ADR 0124 points 8 and 9), as the contact
center's record does: the secret is made by the server with the first save, never typed or
shown, read only by the gate (``webhook_secrets``) and the registrar
(``credentials``). Another Service App gets a new one without a previous: the webhooks of the
previous app sign with a secret that no longer verifies here.

The connection owns its last checks (``organisation_reports``: its Service App check, its
registration check and its delivery test): a removal or another Service App clears them, so the
card never shows a verdict about a previous one.

A save drops the previous Service App's tokens before it writes; the move writes the
connection, then the tokens beside a connection of the same Service App, then the mark. A run
that stops half-way is finished by the next.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from app.adapters.db.credentials import Secrets
from app.adapters.db.record_names import (
    contact_center_credential_name,
    organisation_reports,
    organisation_tokens_name,
    webex_credential_name,
    webex_tokens_name,
)
from app.adapters.webhook_secret_record import (
    INBOUND_KEY,
    PREVIOUS_KEY,
    drop_previous,
    inbound_of,
    made_secret,
    rotate_secret,
    secrets_of,
    tidied_webhook_secret,
)
from app.domain.contact_center import ContactCenterKind
from app.domain.webex_connection import MovePlan, WebexConnection, WebexConnectionChange
from app.domain.webhook_secrets import WebhookSecrets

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
        webhook: The secrets of its webhook address; ``None`` before they are made.
        inbound_enabled: Whether its address handles its events (ADR 0124 point 9); a record
            without the field reads as on.
    """

    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)
    api_base_url: str | None = None
    webhook: WebhookSecrets | None = None
    inbound_enabled: bool = True

    @property
    def view(self) -> WebexConnection:
        """Return the connection as the domain sees it: whether each secret is set."""
        return WebexConnection(
            self.client_id,
            self.api_base_url,
            has_client_secret=bool(self.client_secret),
            has_refresh_token=bool(self.refresh_token),
            webhook_secret_at=self.webhook.rotated_at if self.webhook else None,
            has_previous_webhook_secret=bool(self.webhook and self.webhook.previous),
            inbound_enabled=self.inbound_enabled,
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
        return WebexCredentials(
            _text(record, "client_id"),
            _text(record, "client_secret"),
            _text(record, "refresh_token"),
            _text(record, "api_base_url") or None,
            secrets_of(record),
            inbound_of(record),
        )

    async def save(
        self, organisation_id: int, change: WebexConnectionChange, now: datetime
    ) -> None:
        """Store the connection; a ``None`` secret keeps the stored one.

        A changed client id or API host is another Service App: the access tokens the previous
        one was given and its last checks are deleted first, so none of them is ever used on its
        behalf, and a save that stops before the write leaves nothing of the previous one. The
        tokens are deleted again after the write: a start-up move that copied the previous app's
        tokens in between (``move``) leaves none behind. The webhook secret is made with the first
        save; another Service App gets a new one, and the previous one goes with it.
        """
        stored = await self.get(organisation_id)
        moves = stored is not None and change.moves(stored)
        if moves:
            await self._forget(organisation_id)

        def apply(stored: dict[str, object] | None) -> dict[str, object]:
            record = dict(stored or {})
            record["client_id"] = change.client_id
            if change.api_base_url is None:
                record.pop("api_base_url", None)
            else:
                record["api_base_url"] = change.api_base_url
            if change.client_secret is not None:
                record["client_secret"] = change.client_secret
            if change.refresh_token is not None:
                record["refresh_token"] = change.refresh_token
            tidied_webhook_secret(record, now)
            return made_secret(record, now) if moves or secrets_of(record) is None else record

        await self._store.update(webex_credential_name(organisation_id), apply, now)
        if moves:
            await self._store.delete(webex_tokens_name(organisation_id))

    async def delete(self, organisation_id: int) -> None:
        """Remove the connection, its secrets, the access tokens it was given and its checks."""
        await self._forget(organisation_id)
        await self._store.delete(webex_credential_name(organisation_id))

    async def webhook_secrets(self, organisation_id: int) -> WebhookSecrets | None:
        """Return the secrets of the connection's webhook address; for the gate only."""
        record = await self._store.get(webex_credential_name(organisation_id))
        return secrets_of(record) if record is not None else None

    async def ensure_webhook_secret(self, organisation_id: int, now: datetime) -> bool:
        """Make the webhook secret of a connection without one; ``False`` without a connection.

        Read and written in one locked transaction, so a rotation or a save in between keeps its
        secret.
        """
        found = False

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            nonlocal found
            if record is None:
                return None
            found = True
            return made_secret(record, now) if secrets_of(record) is None else None

        await self._store.update(webex_credential_name(organisation_id), apply, now)
        return found

    async def rotate_webhook_secret(self, organisation_id: int, now: datetime) -> bool:
        """Replace the webhook secret; the one before is kept as the previous one (point 7).

        ``app.domain.webhook_secrets.rotated`` is the rule, as for the contact center. ``False``
        without a connection.
        """
        found = False

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            nonlocal found
            if record is None:
                return None
            found = True
            return rotate_secret(record, now)

        await self._store.update(webex_credential_name(organisation_id), apply, now)
        return found

    async def set_inbound_enabled(self, organisation_id: int, enabled: bool, now: datetime) -> None:
        """Pause or resume the address (ADR 0124 point 9): that one field, in one locked update.

        Nothing happens for an organisation whose record went away in the meantime.
        """

        def apply(record: dict[str, object] | None) -> dict[str, object] | None:
            if record is None:
                return None
            tidied_webhook_secret(record, now)
            record[INBOUND_KEY] = enabled
            return record

        await self._store.update(webex_credential_name(organisation_id), apply, now)

    async def drop_expired_previous(
        self, organisation_ids: Sequence[int], now: datetime, overlap: timedelta
    ) -> int:
        """Remove the previous webhook secrets whose overlap has ended; return how many went."""
        names = [webex_credential_name(i) for i in organisation_ids]
        removed = 0
        for name, record in (await self._store.get_many(names)).items():
            removed += await drop_previous(
                self._store, name, record, secrets_of, PREVIOUS_KEY, now, overlap
            )
        return removed

    async def _forget(self, organisation_id: int) -> None:
        """Delete what the connection's Service App was given: its tokens and its last checks."""
        await self._store.delete(webex_tokens_name(organisation_id))
        for name in organisation_reports(organisation_id):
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
