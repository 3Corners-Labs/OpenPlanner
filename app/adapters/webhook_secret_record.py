"""The webhook secret and the pause of an address, as fields of a sealed record (ADR 0124).

An organisation's connection is one sealed record in ``integration_credentials``: its
contact center's (``contact-center:{org}``, ADR 0032) and its Webex connection's
(``webex:{org}``, ADR 0131). Each has a webhook address of its own, and both records keep its
secret and its pause in the same fields, read and changed here only:

- ``webhook_secret``: made by the server (``new_webhook_secret``), never typed or shown;
- ``webhook_secret_at``: when it was made or rotated;
- ``previous_webhook_secret``: the one before the last rotation, while its overlap may still
  run (ADR 0124 point 8); removed at a write once no setting could keep it
  (``tidied_webhook_secret``) and by the periodic sweep, which knows the live overlap
  (``drop_previous``);
- ``inbound_enabled``: the pause of ADR 0124 point 9; a record without the field reads as on,
  and only a stored ``False`` pauses.

The functions change a record in place inside the caller's locked update; the stores decide
which record and when.
"""

import secrets as random
from collections.abc import Callable
from datetime import datetime, timedelta

from app.adapters.db.credentials import Secrets
from app.domain.webhook_secrets import OVERLAP_MAX, WebhookSecrets, rotated, settled

WEBHOOK_SECRET_BYTES = 32
"""Random bytes of a generated webhook secret: 43 URL-safe characters (WxCC wants 32–256)."""

PREVIOUS_KEY = "previous_webhook_secret"
"""The field of the sealed record that holds the secret before the last rotation."""

INBOUND_KEY = "inbound_enabled"
"""The field of the pause (ADR 0124 point 9)."""


def new_webhook_secret() -> str:
    """Return a fresh webhook secret (URL-safe, never typed or shown)."""
    return random.token_urlsafe(WEBHOOK_SECRET_BYTES)


def time_of(value: object) -> datetime | None:
    """Return a stored ISO time, or ``None`` for anything else."""
    return datetime.fromisoformat(value) if isinstance(value, str) else None


def secrets_of(record: dict[str, object]) -> WebhookSecrets | None:
    """Return the webhook secrets a sealed record holds, or ``None`` without a current one."""
    current, previous = record.get("webhook_secret"), record.get(PREVIOUS_KEY)
    if not isinstance(current, str) or not current:
        return None
    return WebhookSecrets(
        current,
        previous if isinstance(previous, str) and previous else None,
        time_of(record.get("webhook_secret_at")),
    )


def write_secrets(record: dict[str, object], secrets: WebhookSecrets) -> None:
    """Put ``secrets`` into ``record``; a missing previous secret leaves no field behind."""
    record["webhook_secret"] = secrets.current
    record["webhook_secret_at"] = secrets.rotated_at.isoformat() if secrets.rotated_at else None
    if secrets.previous is None:
        record.pop(PREVIOUS_KEY, None)
    else:
        record[PREVIOUS_KEY] = secrets.previous


def made_secret(record: dict[str, object], now: datetime) -> dict[str, object]:
    """Give ``record`` a new webhook secret without a previous one, and return it."""
    write_secrets(record, WebhookSecrets(new_webhook_secret(), None, now))
    return record


def rotate_secret(record: dict[str, object], now: datetime) -> dict[str, object]:
    """Replace the webhook secret; the current one becomes the previous one (point 8)."""
    write_secrets(record, rotated(secrets_of(record), new_webhook_secret(), now))
    return record


def inbound_of(record: dict[str, object]) -> bool:
    """Return whether the record's address handles its events: off only when stored off."""
    return record.get(INBOUND_KEY) is not False


def tidied_webhook_secret(record: dict[str, object], now: datetime) -> dict[str, object]:
    """Drop a previous webhook secret that no setting could keep alive any more, at a write."""
    held = secrets_of(record)
    if held is not None and held.previous is not None:
        if settled(held, now, OVERLAP_MAX).previous is None:
            record.pop(PREVIOUS_KEY, None)
    return record


async def drop_previous(
    store: Secrets,
    name: str,
    record: dict[str, object],
    read: Callable[[dict[str, object]], WebhookSecrets | None],
    key: str,
    now: datetime,
    overlap: timedelta,
) -> int:
    """Remove the previous secret ``key`` of one stored record if its overlap has ended.

    The record is changed where it is read, so a rotation that happened in the meantime (its
    overlap running) is not overwritten.
    """
    held = read(record)
    if held is None or held.previous is None:
        return 0
    if settled(held, now, overlap).previous is not None:
        return 0
    dropped = False

    def apply(current: dict[str, object] | None) -> dict[str, object] | None:
        nonlocal dropped
        found = read(current) if current else None
        if current is None or found is None or found.previous is None:
            return None
        if settled(found, now, overlap).previous is not None:
            return None  # rotated again in the meantime: its overlap is running
        current.pop(key, None)
        dropped = True
        return current

    await store.update(name, apply, now)
    return int(dropped)
