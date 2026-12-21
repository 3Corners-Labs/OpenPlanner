"""Security events: attempts on public entry points and failing credentials (ADR 0034, 0053).

A webhook with a bad signature, a rate-limit flood, a bot filling in the honeypot, a
cross-site POST, a failed admin login or a guessed token says something about the platform's
security, not about one group: it is a global event of category ``security``, so only the
superuser sees it in the portal, and it is shipped to the log platform. Each one names its
caller by pseudonym (``client:<pseudonym>``, ``app.domain.client_pseudonym``), never by
address. A flood must not fill the table, so per kind of event and caller at most one is
written per window; the next one after the window says how many were held back:

    first rejection ─► event (detail ``source:webex,client:3f2a…``)
    ...999 more within the window ─► counted only
    first one after the window ─► event (detail ``source:webex,client:3f2a…,suppressed:999``)

At most ``max_sources`` windows are kept; beyond that, expired ones are dropped first and
further callers count together under client ``many``, so a distributed attack costs bounded
memory and rows. The counters live in memory per process (web and worker each keep their
own), so a restart loses at most one window's count; the container log still has every line.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Category, Outcome, Source
from app.domain.client_pseudonym import MANY_CLIENTS, admit
from app.domain.errors import ErrorCode
from app.domain.ports import Clock, UnitOfWork
from app.domain.tenant_context import TenantGuard, platform_work
from app.domain.tunable import value_of

WEBHOOK_REJECTED = "webhook.rejected"
"""A webhook whose signature or timestamp did not verify."""

TOKEN_REFRESH_FAILED = "webex.token_refresh"  # noqa: S105  # nosec B105 - an event key
"""Webex refused, or could not be reached for, a token refresh."""

DATABASE_ERROR = "database.error"
"""A request failed on a database error that is not a busy lock (ASVS V16.3.4): our own failure."""

DATABASE_FAILED = "database_error"
"""Reason of ``database.error``; the detail names the surface (``surface:web``, …)."""

INVALID_SIGNATURE = "invalid_signature"
"""Reason of a rejected webhook."""

RATE_LIMITED = "request.rate_limited"
"""A caller went over a rate limit (ADR 0053)."""

TOO_MANY_REQUESTS = "too_many_requests"
"""Reason of ``request.rate_limited``."""

REQUEST_REJECTED = "request.rejected"
"""A request refused before it reached the domain (ADR 0053)."""

HONEYPOT = "honeypot"
"""Reason of ``request.rejected``: the hidden form field was filled in (a bot)."""

CROSS_SITE = "cross_site"
"""Reason of ``request.rejected``: the browser marked the POST as cross-site."""

ORIGIN_MISMATCH = "origin_mismatch"
"""Reason of ``request.rejected``: without Fetch Metadata, ``Origin`` was another site."""

TOKEN_REJECTED = "token.rejected"  # noqa: S105  # nosec B105 - an event key
"""A token or link that matches nothing: guessed, forged or long expired (ADR 0053)."""

UNKNOWN_TOKEN = "unknown_token"  # noqa: S105  # nosec B105 - a reason code
"""Reason of ``token.rejected``: an unknown bearer token on the machine API."""

UNKNOWN_MANAGEMENT_LINK = "unknown_management_link"
"""Reason of ``token.rejected``: a ``/b/{token}`` link that matches no booking."""

LINK_REQUIRED = "link_required"
"""Reason of ``token.rejected``: a ``/b/m/{ref}`` page without a link session that holds it."""

TENANT_BOUNDARY = "tenancy.boundary"
"""The second lock refused a row of another organisation (ADR 0138 point 6)."""

WAF_BURST = "waf.burst"
"""One caller had many findings of the proxy's WAF in a short time (ADR 0129 step 4)."""

MANY_FINDINGS = "many_findings"
"""Reason of ``waf.burst``: ``waf_burst_findings`` within ``waf_burst_minutes``."""


@dataclass
class _Window:
    """When the current window of one kind of event started and how many it held back."""

    started: datetime
    suppressed: int = 0


class SecurityLog:
    """Writes global security events, at most one per kind per window.

    Args:
        uow: Opens database transactions.
        clock: Current time.
        window: How long further events of the same kind are only counted.
        max_sources: How many windows (kinds × callers) are kept at most.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        window: timedelta | Callable[[], timedelta],
        *,
        max_sources: int | Callable[[], int] = 1000,
    ) -> None:
        """Store the collaborators; no window is open yet."""
        self._uow = uow
        self._clock = clock
        self._window = window
        self._max_sources = max_sources
        self._windows: dict[tuple[str, str, str, str], _Window] = {}

    async def record(
        self,
        action: str,
        outcome: Outcome,
        *,
        reason: str = "",
        detail: str = "",
        client: str = "",
        actor: str = SYSTEM_ACTOR,
        per: str = "",
    ) -> bool:
        """Write the event unless one of the same kind was written within the window.

        Args:
            action: Event key, e.g. ``webhook.rejected``.
            outcome: ``denied`` for a refused caller, ``failure`` for our own failing call.
            reason: Machine-readable reason, e.g. ``invalid_signature``.
            detail: Machine keys, e.g. ``source:webex``; never values from the request.
            client: Pseudonym of the caller (``ClientPseudonyms``); empty for our own calls.
            actor: Who acted: ``system``, or ``anonymous`` for a visitor trying to log in.
            per: Who keeps a window of their own without being written in the detail, in
                place of ``client`` (the actor of a breach of the second lock, which is the
                event's actor); bounded by the same cap of sources.

        Returns:
            Whether an event was written (``False``: only counted).
        """
        now = self._clock.now()
        length = value_of(self._window)
        source = client or per  # one bounded slot: past the cap every source shares "many"
        key = admit(
            self._windows,
            (action, reason, detail, source),
            (action, reason, detail, MANY_CLIENTS),
            value_of(self._max_sources),
            lambda window: now - window.started >= length,
        )
        window = self._windows.get(key)
        if window is not None and now - window.started < length:
            window.suppressed += 1
            return False
        held_back = window.suppressed if window is not None else 0
        pending = self._windows[key] = _Window(now)
        shown = key[3] if client else ""  # a pseudonym is written; ``per`` never is
        try:
            await self._write(now, actor, action, outcome, reason, detail, shown, held_back)
        except BaseException:
            # Not written (an error, or the task cancelled): the next event of its kind is
            # written, with what this one held back and what came in while it was pending.
            self._windows[key] = _Window(now - length, held_back + pending.suppressed)
            raise
        return True

    async def _write(
        self,
        now: datetime,
        actor: str,
        action: str,
        outcome: Outcome,
        reason: str,
        detail: str,
        client: str,
        held_back: int,
    ) -> None:
        """Write one security event with its client and how many were held back before it."""
        keys = [detail] if detail else []
        if client:
            keys.append(f"client:{client}")
        if held_back:
            keys.append(f"suppressed:{held_back}")
        async with self._uow.locked() as tx:
            await tx.add_audit_event(
                AuditEvent(
                    now,
                    actor,
                    action,
                    outcome,
                    reason,
                    detail=",".join(keys),
                    source=Source.SYSTEM,
                    category=Category.SECURITY,
                )
            )


async def record_breaches(guard: TenantGuard, security: SecurityLog) -> None:
    """Write the breaches the second lock recorded on ``guard`` as security events, and clear them.

    The lock refuses inside the request's or job's own transaction, which rolls back, so the
    edge (the HTTP middleware, the job runner) hands the guard here once the work is over. The
    write is platform work: the event is the installation's, and the request's own context may
    be what refused it. Per table, operation, context and actor at most one event per window, so a
    page that hits a missed filter on every request cannot fill the table. The detail names
    the table and the kind of context, never a row, an id or a value.

    Raises:
        Exception: The first error a write raised, once every breach was tried; the edge logs
            it and goes on.
    """
    breaches, guard.breaches = list(guard.breaches), []
    failed: Exception | None = None
    with platform_work():
        for breach in breaches:
            try:  # one failed write must not drop the other breaches
                await security.record(
                    TENANT_BOUNDARY,
                    Outcome.DENIED,
                    reason=ErrorCode.TENANT_BOUNDARY.value,
                    detail=(
                        f"table:{breach.table},operation:{breach.operation},"
                        f"context:{breach.kind.value}"
                    ),
                    actor=guard.actor,
                    per=guard.actor,  # one person's breach never hides another's
                )
            except Exception as exc:  # noqa: BLE001 - raised once every breach was tried
                failed = failed or exc
    if failed is not None:
        raise failed
