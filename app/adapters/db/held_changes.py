"""SQL queries of the heavy changes that wait for approval (ADR 0162 step 4).

A mixin of ``SqlTransaction``. What a change holds (a form that may carry a secret or a
colleague's address, or a configuration document) is sealed with the ``SecretBox`` (ADR 0008)
under ``held:<id>:request``, and set to NULL the moment the change is over.
"""

import base64
import json
from dataclasses import asdict
from datetime import timedelta
from typing import Any, Protocol

from cryptography.exceptions import InvalidTag
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.crypto import SecretBox
from app.adapters.db.models import HeldChangeRow
from app.adapters.db.record_names import held_request_name
from app.domain.held_changes import (
    ApprovalMode,
    HeldChange,
    HeldKind,
    HeldRequest,
    HeldState,
    Line,
)


class _Transaction(Protocol):
    """What these queries need from ``SqlTransaction``."""

    _session: AsyncSession
    _box: SecretBox | None


def _packed(request: HeldRequest) -> bytes:
    """Return a request as the bytes that are sealed."""
    document = request.document
    return json.dumps(
        {
            "path": request.path,
            "body": request.body,
            "lines": [asdict(line) for line in request.lines],
            "document": base64.b64encode(document).decode() if document is not None else None,
            "passphrase": request.passphrase,
        }
    ).encode()


def _unpacked(opened: bytes) -> HeldRequest:
    """Return the request that ``_packed`` wrote."""
    held: dict[str, Any] = json.loads(opened)
    document = held["document"]
    return HeldRequest(
        path=held["path"],
        body=held["body"],
        lines=tuple(Line(**line) for line in held["lines"]),
        document=base64.b64decode(document) if document is not None else None,
        passphrase=held["passphrase"],
    )


def _change(row: HeldChangeRow, box: SecretBox | None) -> HeldChange:
    """Map a row to the domain; a request that no configured key opens reads as gone."""
    request = None
    if box is not None and row.request_nonce is not None and row.request_ciphertext is not None:
        try:
            name = held_request_name(row.id)
            request = _unpacked(box.open(name, row.request_nonce, row.request_ciphertext))
        except InvalidTag:
            request = None
    return HeldChange(
        id=row.id,
        kind=HeldKind(row.kind),
        organisation=row.organisation,
        mode=ApprovalMode(row.mode),
        wait=timedelta(hours=row.wait_hours),
        proposer=row.proposer,
        proposed_at=row.proposed_at,
        salt=row.salt,
        token_hash=row.token_hash,
        state=HeldState(row.state),
        told=tuple(int(t) for t in row.told.split(",") if t),
        told_at=row.told_at,
        tries=row.tries,
        tell_at=row.tell_at,
        approved_at=row.approved_at,
        claimed_at=row.claimed_at,
        closed_at=row.closed_at,
        request=request,
    )


class HeldChangeQueries:
    """Reads and writes the heavy changes that wait."""

    async def add_held_change(self: _Transaction, change: HeldChange) -> int:
        """Store a new change with its request sealed; return its id."""
        if self._box is None or change.request is None:
            raise RuntimeError("no settings key, or nothing to hold")
        row = HeldChangeRow(
            kind=change.kind.value,
            organisation=change.organisation,
            mode=change.mode.value,
            wait_hours=int(change.wait.total_seconds() // 3600),
            proposer=change.proposer,
            proposed_at=change.proposed_at,
            salt=change.salt,
            token_hash=change.token_hash,
            state=change.state.value,
            told="",
            tries=0,
        )
        self._session.add(row)
        await self._session.flush()  # the id is part of the name it is sealed under
        row.request_nonce, row.request_ciphertext = self._box.seal(
            held_request_name(row.id), _packed(change.request)
        )
        await self._session.flush()
        return row.id

    async def held_changes(self: _Transaction) -> list[HeldChange]:
        """Return every change that is kept, the newest first."""
        rows = await self._session.scalars(select(HeldChangeRow).order_by(HeldChangeRow.id.desc()))
        return [_change(row, self._box) for row in rows]

    async def count_open_held_changes(self: _Transaction) -> int:
        """Return how many can still happen; what they hold stays sealed."""
        states = [s.value for s in HeldState if s.open]
        found = await self._session.scalar(
            select(func.count()).select_from(HeldChangeRow).where(HeldChangeRow.state.in_(states))
        )
        return found or 0

    async def held_change(self: _Transaction, change_id: int) -> HeldChange | None:
        """Return one change."""
        row = await self._session.get(HeldChangeRow, change_id)
        return _change(row, self._box) if row else None

    async def held_change_by_token(self: _Transaction, token_hash: str) -> HeldChange | None:
        """Return the change whose stop link hashes to ``token_hash``."""
        row = await self._session.scalar(
            select(HeldChangeRow).where(HeldChangeRow.token_hash == token_hash)
        )
        return _change(row, self._box) if row else None

    async def save_held_change(self: _Transaction, change: HeldChange) -> None:
        """Store where a change is; without a request, what it held is deleted."""
        row = await self._session.get(HeldChangeRow, change.id)
        if row is None:
            return
        row.state = change.state.value
        row.told = ",".join(map(str, change.told))
        row.told_at = change.told_at
        row.tries = change.tries
        row.tell_at = change.tell_at
        row.approved_at = change.approved_at
        row.claimed_at = change.claimed_at
        row.closed_at = change.closed_at
        if change.closed_at is not None and change.request is None:
            row.request_nonce = row.request_ciphertext = None
        await self._session.flush()

    async def delete_held_change(self: _Transaction, change_id: int) -> None:
        """Remove a change that has been over long enough."""
        await self._session.execute(delete(HeldChangeRow).where(HeldChangeRow.id == change_id))
