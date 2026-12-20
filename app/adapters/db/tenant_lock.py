"""The second lock in the SQL adapter: every row checked against the tenant context (ADR 0138).

The ``Scope`` filters each query; this lock checks, independently, what a statement reads or
writes against the ``TenantGuard`` of the current request or job
(``app.domain.tenant_context``). It is three SQLAlchemy session events, installed once for
every session:

- ``do_orm_execute`` on a select: a *shadow* select with the same FROM, WHERE, order and limit
  that returns only the organisation of each row (``tenant_expressions``), run before the
  statement; on an update or delete: the organisation of every row its WHERE hits, and the
  organisation the new values point at; on an insert: the organisation its values point at.
- ``after_flush``: the organisation of every new row and of every row whose tenant columns
  changed (``session.add``).

A row's organisation follows from the metadata (``TENANT_LINKS``): ``organisations.id`` itself,
an ``organisation_id`` or ``group_id`` column, or a foreign key to a table that has one (a
booking's events, a pool's staffing), followed in SQL. A table with no such link is in
``UNLINKED`` with its reason; a test fails on a table that is in neither.

When a row's organisation is not admitted, the statement is refused with
``TenantBoundaryError`` (code ``tenant_boundary``) before it runs, the breach is recorded on the
guard for the security audit event the edge writes, and a ``tenancy.boundary`` line is logged.
A platform context, or no guard at all (the CLI, start-up), runs no shadow and checks nothing.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import (
    Column,
    ColumnElement,
    Delete,
    FromClause,
    Insert,
    Join,
    Select,
    Table,
    Update,
    event,
    func,
    select,
)
from sqlalchemy.orm import ORMExecuteState, Session, UOWTransaction
from sqlalchemy.orm.attributes import get_history
from sqlalchemy.sql.elements import BindParameter
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.selectable import Alias, CompoundSelect, TableClause
from sqlalchemy.sql.visitors import iterate

from app.adapters.db import models  # noqa: F401 - fills the metadata the links are read from
from app.adapters.db.base import Base
from app.domain.tenant_context import TenantGuard, current_guard

log = structlog.get_logger(__name__)

ORGANISATIONS = "organisations"
_AGGREGATES = frozenset({"count", "sum", "min", "max", "avg", "group_concat", "total"})
SHADOW_OPTION = "tenant_shadow"
"""Execution option on the lock's own statements, so they are not checked again."""

UNLINKED: Mapping[str, str] = {
    "admin_sessions": "a person's login session; the person's organisations come from the claims",
    "api_settings": "installation-wide settings of the machine API",
    "audit_events": "the installation's ledger; organisation and group are slugs, filtered by "
    "the Scope (the tenant's own audit is ADR 0138 step 9)",
    "certificate_checks": "the installation's own certificate",
    "closure_images": "images are referenced by a closure, which carries the organisation",
    "data_migrations": "the installation's data migrations",
    "db_load_hour": "load of the installation's database, no rows of an organisation",
    "diagnostic_modes": "installation-wide switch",
    "holiday_calendars": "shared catalogue (ADR 0138 point 17); an organisation links to it",
    "holidays": "days of a shared calendar",
    "instance": "the installation's processes",
    "integration_credentials": "sealed credentials, owned through the row that names them",
    "integration_reports": "the installation's integration checks",
    "log_destinations": "the installation's log shipping",
    "log_destination_status": "the installation's log shipping",
    "maintenance_state": "installation-wide switch",
    "own_certificates": "the installation's certificate",
    "participant_link_sessions": "a participant's browser session; its bookings are checked",
    "platform_settings": "class C settings of the installation",
    "public_address_checks": "the installation's address",
    "release_checks": "the installation's updates",
    "release_listing": "the installation's updates",
    "retired_login_suffixes": "the installation's login suffixes",
    "roles": "custom roles of the installation's matrix",
    "running_versions": "the installation's processes",
    "settings_version": "class C settings of the installation",
    "staff": "a person may work for several organisations; memberships carry the slug",
    "staff_memberships": "a person's organisations, by slug, filtered by the Scope",
    "staff_refused_entitlements": "a person's refused logins",
    "update_requests": "the installation's updates",
    "usage_rollup_state": "the rollup's own progress",
    "webhook_events": "replay protection of inbound webhooks, before an organisation is known",
    "webhook_secret_sightings": "the installation's webhook secrets",
    "overview_layouts": "a person's own layout",
}
"""Tables whose rows belong to no one organisation, each with the reason."""


@dataclass(frozen=True)
class TenantLink:
    """Columns of a table that name the row's organisation, directly or through a parent.

    Attributes:
        columns: The columns in the table (several for a composite foreign key).
        referred: The table they point at: ``organisations`` (the one value is the organisation
            id) or a table that is itself linked.
        targets: The columns they point at in ``referred``, in the same order.
    """

    columns: tuple[str, ...]
    referred: str
    targets: tuple[str, ...]


_NAMED = {"organisation_id": (ORGANISATIONS, "id"), "group_id": ("groups", "id")}
"""Columns that name an organisation or group without a foreign key (the usage facts)."""


def _links(tables: Iterable[Table]) -> dict[str, tuple[TenantLink, ...]]:
    """Return every linked table with its links, following foreign keys to a fixed point."""
    tables = list(tables)
    found: dict[str, tuple[TenantLink, ...]] = {
        ORGANISATIONS: (TenantLink(("id",), ORGANISATIONS, ("id",)),)
    }
    changed = True
    while changed:
        changed = False
        for table in tables:
            if table.name in found:
                continue
            links = [
                TenantLink(
                    tuple(e.parent.name for e in constraint.elements),
                    constraint.referred_table.name,
                    tuple(e.column.name for e in constraint.elements),
                )
                for constraint in table.foreign_key_constraints
                if constraint.referred_table.name in found
            ]
            if links:
                found[table.name] = tuple(links)
                changed = True
    for table in tables:
        links = list(found.get(table.name, ()))
        covered = {c for link in links for c in link.columns}
        links += [
            TenantLink((name,), referred, (target,))
            for name, (referred, target) in _NAMED.items()
            if name in table.c and name not in covered and table.name != referred
        ]
        if links:
            found[table.name] = tuple(sorted(links, key=lambda link: _rank(table, link)))
    return found


def _rank(table: Table, link: TenantLink) -> tuple[bool, bool, bool]:
    """Order a table's links so the first is the surest.

    The organisation first, then the group, then a required parent before an optional one (a
    booking's closure is optional).
    """
    optional = any(table.c[c].nullable for c in link.columns)
    return (link.referred != ORGANISATIONS, link.referred != "groups", optional)


TENANT_LINKS: Mapping[str, tuple[TenantLink, ...]] = _links(Base.metadata.sorted_tables)
"""Every table whose rows belong to an organisation, with the columns that say which; the first
is the row's own organisation (read checks), all are checked on a write."""

_TABLES: Mapping[str, Table] = {t.name: t for t in Base.metadata.sorted_tables}


def organisation_of(table: FromClause, link: TenantLink) -> ColumnElement[Any]:
    """Return the SQL expression for the organisation id that ``link`` of ``table`` names.

    ``table`` is the table or an alias of it, so the expression follows the statement's FROM.
    """
    if link.referred == ORGANISATIONS:
        column: ColumnElement[Any] = table.c[link.columns[0]]
        return column
    parent = _TABLES[link.referred].alias()
    return (
        select(organisation_of(parent, TENANT_LINKS[link.referred][0]))
        .where(
            *(parent.c[t] == table.c[c] for c, t in zip(link.columns, link.targets, strict=True))
        )
        .limit(1)
        .scalar_subquery()
    )


def tenant_expressions(statement: Select[Any]) -> list[tuple[str, ColumnElement[Any]]]:
    """Return ``(table name, organisation expression)`` for every linked table in the FROM."""
    found: list[tuple[str, ColumnElement[Any]]] = []
    for clause in statement.get_final_froms():
        for name, source in _sources(clause):
            links = TENANT_LINKS.get(name)
            if links:  # a row's own organisation: its first, surest link
                found.append((name, organisation_of(source, links[0])))
    return found


def _sources(clause: FromClause) -> Iterable[tuple[str, FromClause]]:
    """Yield the tables (or their aliases) a FROM element reads, with their table names."""
    if isinstance(clause, Join):
        yield from _sources(clause.left)
        yield from _sources(clause.right)
    elif isinstance(clause, Alias) and isinstance(clause.element, TableClause):
        yield clause.element.name, clause
    elif isinstance(clause, TableClause):
        yield clause.name, clause


def _has_aggregate(statement: Select[Any]) -> bool:
    """Return whether a selected column aggregates rows (``count``, ``sum``, ...)."""
    return any(
        isinstance(element, FunctionElement)
        and str(getattr(element, "name", "")).lower() in _AGGREGATES
        for column in statement.selected_columns
        for element in iterate(column)
    )


def _bare(shadow: Select[Any]) -> Select[Any]:
    """Drop the loader options of the entities the shadow no longer selects."""
    shadow._with_options = ()  # noqa: SLF001 - a fresh copy; no public way to clear them
    return shadow


def shadow_of(statement: Select[Any]) -> tuple[list[str], Select[Any]] | None:
    """Return the shadow of a select: the organisation of each row it would read.

    The shadow keeps the FROM, WHERE, order, limit and offset, so it reads the same rows. A
    grouped select reads the lowest and highest organisation per group; a select that
    aggregates without grouping reads every row the aggregate counts. ``None`` when the select
    reads no linked table.
    """
    expressions = tenant_expressions(statement)
    if not expressions:
        return None
    names = [name for name, _ in expressions]
    if statement._group_by_clauses:  # noqa: SLF001 - no public accessor
        columns: list[ColumnElement[Any]] = []
        for _, expression in expressions:
            columns += [func.min(expression), func.max(expression)]
        names = [n for n in names for _ in range(2)]
        shadow = _bare(statement.with_only_columns(*columns, maintain_column_froms=True))
        return names, shadow.order_by(None).limit(None).offset(None)
    shadow = _bare(
        statement.with_only_columns(*(e for _, e in expressions), maintain_column_froms=True)
    )
    if _has_aggregate(statement):
        shadow = shadow.order_by(None).limit(None).offset(None).distinct()
    return names, shadow


def _check(guard: TenantGuard, operation: str, found: Iterable[tuple[str, Any]]) -> None:
    """Refuse when one of the ``(table, organisation id)`` pairs is not admitted."""
    for table, organisation_id in found:
        if organisation_id is None:
            continue
        if not guard.admits(int(organisation_id)):
            log.warning(
                "tenancy.boundary",
                table=table,
                context=guard.context.kind.value,
                operation=operation,
            )
            raise guard.refuse(table, operation)


def _run(session: Session, statement: Any, parameters: Any = None) -> Sequence[Any]:
    """Run one of the lock's own statements, marked so the lock does not check it again."""
    result = session.execute(statement, parameters, execution_options={SHADOW_OPTION: True})
    return result.all()


def _resolve(session: Session, guard: TenantGuard) -> None:
    """Resolve the slugs of an organisations context to ids, once per guard."""
    if guard.needs_ids:
        table = _TABLES[ORGANISATIONS]
        rows = _run(
            session,
            select(table.c.id).where(table.c.slug.in_(sorted(guard.context.organisations))),
        )
        guard.resolve(frozenset(int(r[0]) for r in rows))


def _organisation_of_value(
    session: Session, link: TenantLink, row: Mapping[str, Any]
) -> int | None:
    """Return the organisation the values of ``link``'s columns in ``row`` point at, or ``None``."""
    values = [row.get(c) for c in link.columns]
    if any(v is None for v in values):
        return None
    if link.referred == ORGANISATIONS:
        return int(str(values[0]))
    parent = _TABLES[link.referred]
    rows = _run(
        session,
        select(organisation_of(parent, TENANT_LINKS[link.referred][0]))
        .where(*(parent.c[t] == v for t, v in zip(link.targets, values, strict=True)))
        .limit(1),
    )
    return None if not rows or rows[0][0] is None else int(rows[0][0])


def _plain(value: Any) -> Any:
    """Return the literal behind a bound value, or ``None`` for an SQL expression."""
    if isinstance(value, BindParameter):
        return value.effective_value
    if isinstance(value, ColumnElement):
        return None
    return value


def _values(statement: Insert | Update, parameters: Any) -> list[Mapping[str, Any]]:
    """Return the rows of values an insert or update writes, by column name."""
    rows: list[Mapping[str, Any]] = []
    given = getattr(statement, "_values", None) or {}
    if given:
        rows.append({_name(k): _plain(v) for k, v in given.items()})
    for multi in getattr(statement, "_multi_values", ()) or ():
        for row in multi:
            if isinstance(row, Mapping):
                rows.append({_name(k): _plain(v) for k, v in row.items()})
    if isinstance(parameters, Mapping):
        rows.append(dict(parameters))
    elif isinstance(parameters, Sequence) and not isinstance(parameters, str | bytes):
        rows += [dict(p) for p in parameters if isinstance(p, Mapping)]
    return rows


def _name(key: Any) -> str:
    """Return the column name of a values key (a column or its name)."""
    return key.name if isinstance(key, Column) else str(getattr(key, "key", key))


def _check_values(
    session: Session, guard: TenantGuard, table: Table, rows: list[Mapping[str, Any]]
) -> None:
    """Refuse values that point at an organisation outside the context."""
    links = TENANT_LINKS.get(table.name, ())
    found = [
        (table.name, _organisation_of_value(session, link, row))
        for row in rows
        for link in links
        if all(c in row for c in link.columns)
    ]
    _check(guard, "write", found)


def _check_dml(state: ORMExecuteState, guard: TenantGuard) -> None:
    """Check the rows an update or delete hits and the organisation its values point at."""
    statement: Update | Delete = state.statement  # type: ignore[assignment]
    table = statement.table
    if not isinstance(table, Table) or table.name not in TENANT_LINKS:
        return
    where = statement.whereclause
    hit = select(organisation_of(table, TENANT_LINKS[table.name][0])).select_from(table)
    parameters = state.parameters
    if where is not None:
        hit = hit.where(where)
    elif isinstance(parameters, Sequence) and parameters:
        return _check_bulk_by_key(state, guard, table)
    given = parameters if isinstance(parameters, Mapping) else None
    rows = _run(state.session, hit.distinct(), given)
    _check(guard, "write", ((table.name, value) for row in rows for value in row))
    if isinstance(statement, Update):
        _check_values(state.session, guard, table, _values(statement, None))
    return None


def _check_bulk_by_key(state: ORMExecuteState, guard: TenantGuard, table: Table) -> None:
    """Check an ORM bulk update or delete by primary key (a list of rows as parameters)."""
    keys = [c.name for c in table.primary_key.columns]
    rows: list[Mapping[str, Any]] = [p for p in state.parameters if isinstance(p, Mapping)]  # type: ignore[union-attr]
    for row in rows:
        if not all(k in row for k in keys):
            continue
        hit = (
            select(organisation_of(table, TENANT_LINKS[table.name][0]))
            .select_from(table)
            .where(*(table.c[k] == row[k] for k in keys))
        )
        found = _run(state.session, hit)
        _check(guard, "write", ((table.name, v) for r in found for v in r))
    _check_values(state.session, guard, table, rows)


def _check_select(state: ORMExecuteState, guard: TenantGuard) -> None:
    """Run the shadow of a select (or of each part of a union) and check what it reads."""
    statement = state.statement
    parts: Sequence[Any] = (
        statement.selects if isinstance(statement, CompoundSelect) else (statement,)
    )
    for part in parts:
        if not isinstance(part, Select):
            continue
        shadow = shadow_of(part)
        if shadow is None:
            continue
        names, query = shadow
        parameters = state.parameters if isinstance(state.parameters, Mapping) else None
        rows = _run(state.session, query, parameters)
        _check(guard, "read", ((names[i], value) for row in rows for i, value in enumerate(row)))


@event.listens_for(Session, "do_orm_execute")
def _on_execute(state: ORMExecuteState) -> None:
    """Check a statement against the tenant guard before it runs."""
    guard = current_guard()
    if guard is None or guard.is_platform or state.execution_options.get(SHADOW_OPTION):
        return
    _resolve(state.session, guard)
    if state.is_select:
        _check_select(state, guard)
    elif state.is_update or state.is_delete:
        _check_dml(state, guard)
    elif state.is_insert:
        statement: Insert = state.statement  # type: ignore[assignment]
        table = statement.table
        if isinstance(table, Table):
            _check_values(state.session, guard, table, _values(statement, state.parameters))


@event.listens_for(Session, "after_flush")
def _on_flush(session: Session, _context: UOWTransaction) -> None:
    """Check every new row, and every row whose tenant columns changed, after a flush."""
    guard = current_guard()
    if guard is None or guard.is_platform:
        return
    _resolve(session, guard)
    for instance in list(session.new) + list(session.dirty):
        table = getattr(type(instance), "__table__", None)
        if not isinstance(table, Table):
            continue
        links = TENANT_LINKS.get(table.name, ())
        mapper = type(instance).__mapper__
        found: list[tuple[str, int | None]] = []
        for link in links:
            keys = [mapper.get_property_by_column(table.c[c]).key for c in link.columns]
            histories = [get_history(instance, k) for k in keys]
            if instance not in session.new and not any(h.has_changes() for h in histories):
                continue
            now = {c: getattr(instance, k) for c, k in zip(link.columns, keys, strict=True)}
            found.append((table.name, _organisation_of_value(session, link, now)))
            before = {
                c: (h.deleted[0] if h.deleted else getattr(instance, k))
                for c, k, h in zip(link.columns, keys, histories, strict=True)
            }
            if before != now:
                found.append((table.name, _organisation_of_value(session, link, before)))
        _check(guard, "write", found)
