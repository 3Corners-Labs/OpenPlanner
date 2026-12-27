"""The tenant context of a request or job, and the second lock's decision (ADR 0138 point 6).

The ``Scope`` decides what a query may show; this module is the lock beside it. Every request
and every job runs inside ``tenant_scope()`` and carries a ``TenantGuard``: the organisations
it acts for, or *platform* for work across organisations. The SQL adapter asks the guard about
the organisation of every row it reads or writes (``admits``) and refuses the statement when
the answer is no. The two are independent: a missed ``Scope`` filter is caught by the lock, a
wrong context by the filter.

    request / job ─► tenant_scope()       unbound: the first organisation met binds it
                  ─► narrow_tenant(ctx)   once the edge knows who acts (admin, API client)
                  ─► platform_work()      a declared read or write across organisations
                  ─► SQL adapter          guard.admits(organisation id) for every row

Outside a request or job (the CLI, start-up, tests that call the adapter directly) there is
no guard and nothing is checked: those callers are the operator's, not a tenant's. The lock
runs in single mode too, so every installation tests it. Plain Python: the adapter and the
edges import it, it imports neither.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum

from app.domain.api_clients import ApiClient
from app.domain.audit import ANONYMOUS_ACTOR
from app.domain.authorization import Principal, Reach, reaches
from app.domain.errors import DomainError, ErrorCode


class TenantKind(StrEnum):
    """What a tenant context admits."""

    PLATFORM = "platform"
    """Work across organisations: the superuser, platform jobs, a declared platform read."""
    ORGANISATIONS = "organisations"
    """A fixed set of organisations: an admin's, an API client's."""
    UNBOUND = "unbound"
    """Not known yet: the first organisation a row belongs to binds it (public pages, jobs)."""


@dataclass(frozen=True)
class TenantContext:
    """For whom a request or job acts.

    Attributes:
        kind: What the context admits.
        organisations: The organisation slugs of an ``ORGANISATIONS`` context; empty otherwise.
    """

    kind: TenantKind
    organisations: frozenset[str] = frozenset()

    @classmethod
    def platform(cls) -> "TenantContext":
        """The context of work across organisations."""
        return cls(TenantKind.PLATFORM)

    @classmethod
    def unbound(cls) -> "TenantContext":
        """The context of a request or job that has not met an organisation yet."""
        return cls(TenantKind.UNBOUND)

    @classmethod
    def for_organisations(cls, slugs: frozenset[str]) -> "TenantContext":
        """The context of the organisations ``slugs``; empty admits no organisation's row."""
        return cls(TenantKind.ORGANISATIONS, slugs)

    @classmethod
    def for_client(cls, client: ApiClient) -> "TenantContext":
        """The context of a machine API client: its one organisation (ADR 0023).

        The operations client has none (ADR 0159): its routes work on the installation, and its
        scopes, not this lock, keep it away from what belongs to an organisation's teams.
        """
        if client.organisation is None:
            return cls.platform()
        return cls.for_organisations(frozenset({client.organisation}))

    @classmethod
    def for_principal(cls, principal: Principal) -> "TenantContext":
        """The context of an admin.

        Platform for a role that reaches everything, else the organisations of the person's
        grants, whatever the permission of the route. The lock follows the controller
        boundary, not the person's rights: a group manager acts for the group's organisation,
        and the ``Scope`` narrows to the group.
        """
        if Reach.EVERYTHING in reaches(principal):
            return cls.platform()
        return cls.for_organisations(
            frozenset(g.organisation for g in principal.grants if g.organisation)
        )


@dataclass(frozen=True)
class Breach:
    """A row the lock refused, for the security audit event (no ids, no personal data).

    Attributes:
        table: The table the row is in.
        kind: The kind of the context that refused it.
        operation: ``read`` or ``write``.
    """

    table: str
    kind: TenantKind
    operation: str


class TenantBoundaryError(DomainError):
    """The second lock refused a row of an organisation outside the tenant context."""

    def __init__(self, breach: Breach) -> None:
        """Carry the code ``tenant_boundary`` and the table, never the row."""
        super().__init__(ErrorCode.TENANT_BOUNDARY, breach.table)
        self.breach = breach


@dataclass
class TenantGuard:
    """The tenant context of one request or job, with what it has met so far.

    Attributes:
        context: For whom the request or job acts.
        actor: Who acts, for the audit event of a breach: the admin's subject or an API
            client's actor once the edge knows; ``anonymous`` until then.
        breaches: What the lock refused, written to the audit by the edge afterwards.
        parent: For the guard of ``platform_work()``, the request's or job's own guard: rows
            a flush writes there are the request's, checked against it.
    """

    context: TenantContext
    actor: str = ANONYMOUS_ACTOR
    breaches: list[Breach] = field(default_factory=list)
    parent: "TenantGuard | None" = None
    _admitted: frozenset[int] | None = None
    _bound: int | None = None

    @property
    def is_platform(self) -> bool:
        """Whether the lock admits every organisation (nothing to check)."""
        return self.context.kind is TenantKind.PLATFORM

    @property
    def needs_ids(self) -> bool:
        """Whether the adapter must still resolve the context's slugs to organisation ids."""
        return self.context.kind is TenantKind.ORGANISATIONS and self._admitted is None

    def resolve(self, organisation_ids: frozenset[int]) -> None:
        """Record the ids of the context's organisation slugs, as the adapter found them."""
        self._admitted = organisation_ids

    def admits(self, organisation_id: int) -> bool:
        """Return whether a row of ``organisation_id`` may be read or written.

        An unbound context binds to the first organisation it is asked about.

        Raises:
            LookupError: For an ``ORGANISATIONS`` context whose ids were not resolved (a
                programming error in the adapter).
        """
        kind = self.context.kind
        if kind is TenantKind.PLATFORM:
            return True
        if kind is TenantKind.UNBOUND:
            if self._bound is None:
                self._bound = organisation_id
            return organisation_id == self._bound
        if self._admitted is None:  # pragma: no cover - the adapter resolves first
            raise LookupError("tenant context not resolved")
        return organisation_id in self._admitted

    def refuse(self, table: str, operation: str) -> TenantBoundaryError:
        """Record a breach on ``table`` and return the error that refuses the statement."""
        breach = Breach(table, self.context.kind, operation)
        self.breaches.append(breach)
        return TenantBoundaryError(breach)

    def narrow(self, context: TenantContext, actor: str) -> None:
        """Replace the context once the edge knows who acts; forget what was resolved."""
        self.context = context
        self.actor = actor
        self._admitted = None
        self._bound = None


_GUARD: ContextVar[TenantGuard | None] = ContextVar("tenant_guard", default=None)


def current_guard() -> TenantGuard | None:
    """Return the guard of the current request or job; ``None`` outside one."""
    return _GUARD.get()


@contextmanager
def tenant_scope(context: TenantContext | None = None) -> Iterator[TenantGuard]:
    """Run a request or job with its own guard, unbound unless ``context`` says otherwise.

    The previous guard is restored afterwards, so a guard never leaks into the next request or
    job that runs in the same task.
    """
    guard = TenantGuard(context or TenantContext.unbound())
    token = _GUARD.set(guard)
    try:
        yield guard
    finally:
        _GUARD.reset(token)


def narrow_tenant(context: TenantContext, actor: str) -> None:
    """Set the context of the current request or job and who acts; nothing outside one."""
    guard = _GUARD.get()
    if guard is not None:
        guard.narrow(context, actor)


@contextmanager
def platform_work() -> Iterator[None]:
    """Run a declared read or write across organisations with a platform guard.

    For the few places that must see several organisations by design (choosing the identity
    provider by email domain, a sweep over every organisation, writing the lock's own audit
    event); every use names its reason in a comment. The request's own guard comes back after.
    Statements run here are not checked; rows an ORM flush writes here (an autoflush of the
    request's pending rows, or an ORM write) are still checked against the request's or job's
    own guard, so a declared write across organisations inside a request is a Core statement.
    """
    parent = _GUARD.get()
    token = _GUARD.set(TenantGuard(TenantContext.platform(), parent=parent))
    try:
        yield
    finally:
        _GUARD.reset(token)
