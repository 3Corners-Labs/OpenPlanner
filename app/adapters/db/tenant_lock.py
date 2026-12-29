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
from typing import Any, NoReturn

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
from sqlalchemy.orm.context import FromStatement
from sqlalchemy.sql.elements import BindParameter, ClauseElement, TextClause
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.selectable import (
    Alias,
    AliasedReturnsRows,
    CompoundSelect,
    TableClause,
    TextualSelect,
)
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
    "global_texts": "the platform layer of texts, the same for every organisation",
    "held_changes": "proposals of the installation's superusers (ADR 0162); a slug, no owner",
    "holiday_calendars": "shared catalogue (ADR 0138 point 17); an organisation links to it",
    "holidays": "days of a shared calendar",
    "instance": "the installation's processes",
    "integration_credentials": "sealed credentials, owned through the row that names them",
    "integration_reports": "the installation's integration checks",
    "languages": "the installation's languages, the same for every organisation",
    "log_destinations": "the installation's log shipping",
    "log_destination_status": "the installation's log shipping",
    "mail_domain_checks": "the installation's sender domain verdicts, kept by domain",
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
    "webhook_secret_sightings": "the installation's webhook secrets",  # nosec B105 - a reason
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


def _own_organisation(table: Table) -> Select[Any]:
    """Return a select of the organisation of each row of ``table`` (its first, surest link)."""
    return select(organisation_of(table, TENANT_LINKS[table.name][0])).select_from(table)


def tenant_expressions(
    statement: Select[Any], outer: frozenset[FromClause] = frozenset()
) -> list[tuple[str, ColumnElement[Any]]]:
    """Return ``(table name, organisation expression)`` for every linked table in the FROM.

    ``outer`` are the tables a nested select correlates to: it reads the outer row there,
    which the outer select already checks.
    """
    found: list[tuple[str, ColumnElement[Any]]] = []
    for name, source in _sources(statement):
        links = TENANT_LINKS.get(name)
        if links and source not in outer:  # a row's own organisation: its first, surest link
            found.append((name, organisation_of(source, links[0])))
    return found


def _correlated(inner: Select[Any], enclosing: frozenset[FromClause]) -> frozenset[FromClause]:
    """Return the tables of ``enclosing`` that SQLAlchemy correlates ``inner`` to.

    Its own rule: an explicit ``correlate()`` or ``correlate_except()``, else automatic
    correlation only for a select with more than one FROM. A select of one table, the same
    as the outer one, is not correlated and reads every row of it: that one is checked.
    """
    froms = frozenset(source for _, source in _sources(inner)) & enclosing
    explicit = inner._correlate  # noqa: SLF001 - no public accessor
    excepted = inner._correlate_except  # noqa: SLF001
    if explicit:
        return froms & frozenset(explicit)
    if excepted is not None:
        return froms - frozenset(excepted)
    if inner._auto_correlate and len(inner.get_final_froms()) > 1:  # noqa: SLF001
        return froms
    return frozenset()


def _sources(statement: Select[Any]) -> list[tuple[str, FromClause]]:
    """Return the tables (or their aliases) in the FROM of ``statement``, with their names."""
    return [pair for clause in statement.get_final_froms() for pair in _tables(clause)]


def _tables(clause: FromClause) -> Iterable[tuple[str, FromClause]]:
    """Yield the tables (or their aliases) a FROM element reads, with their table names."""
    if isinstance(clause, Join):
        yield from _tables(clause.left)
        yield from _tables(clause.right)
    elif isinstance(clause, Alias) and isinstance(clause.element, TableClause):
        yield clause.element.name, clause
    elif isinstance(clause, TableClause):
        yield clause.name, clause


def _subqueries(clause: FromClause) -> Iterable[Select[Any] | CompoundSelect[Any]]:
    """Yield the selects behind a FROM element that is a subquery or CTE (also inside a join)."""
    if isinstance(clause, Join):
        yield from _subqueries(clause.left)
        yield from _subqueries(clause.right)
    elif isinstance(clause, AliasedReturnsRows) and isinstance(
        clause.element, Select | CompoundSelect
    ):
        yield clause.element


def _inner_selects(elements: Iterable[ClauseElement]) -> list[Select[Any]]:
    """Return the selects nested in ``elements`` (scalar, ``IN``, ``EXISTS``), outermost only."""
    found: list[Select[Any]] = []
    stack = list(elements)
    while stack:
        element = stack.pop()
        if isinstance(element, Select):
            found.append(element)
        elif isinstance(element, CompoundSelect):
            found += [part for part in element.selects if isinstance(part, Select)]
        else:
            stack.extend(element.get_children())
    return found


def _nested(statement: Select[Any]) -> list[Select[Any]]:
    """Return the selects nested in the columns, the WHERE and the HAVING of ``statement``."""
    having = statement._having_criteria  # noqa: SLF001 - no public accessor
    where = (statement.whereclause,) if statement.whereclause is not None else ()
    return _inner_selects((*statement.selected_columns, *where, *having))


def _uncorrelated(
    statement: Select[Any], outer: frozenset[FromClause] = frozenset()
) -> Iterable[Select[Any]]:
    """Yield the nested selects that correlate to no enclosing table, at any depth.

    Such a select reads the same rows whatever the outer row, also when the outer select
    returns none (``WHERE EXISTS (...)`` as a test of another organisation's rows), so it is
    checked on its own, like a subquery in the FROM.
    """
    enclosing = outer | {source for _, source in _sources(statement)}
    for inner in _nested(statement):
        if _correlated(inner, enclosing):
            yield from _uncorrelated(inner, enclosing)
        else:
            yield inner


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


def _every(expression: ColumnElement[Any]) -> ColumnElement[Any]:
    """Return every distinct organisation of ``expression`` over a set of rows, comma-joined."""
    return func.group_concat(expression.distinct())


def _row_expressions(
    statement: Select[Any], outer: frozenset[FromClause] = frozenset()
) -> list[tuple[str, ColumnElement[Any]]]:
    """Return the organisation expressions of one row of ``statement``, nested selects included.

    A select nested in the columns, the WHERE or the HAVING (a scalar subquery, ``IN``,
    ``EXISTS``) reads rows too: each becomes a correlated scalar subquery that returns every
    organisation it reads, comma-joined, so the shadow checks it on the same row. The tables
    it correlates to are the outer select's, checked there: aggregating over their columns
    would make the aggregate the outer select's and collapse the shadow to one row.
    """
    found = tenant_expressions(statement, _correlated(statement, outer))
    enclosing = outer | {source for _, source in _sources(statement)}
    for inner in _nested(statement):
        if not _correlated(inner, enclosing):
            continue  # reads on its own, so ``_uncorrelated`` has it checked on its own
        for name, expression in _row_expressions(inner, enclosing):
            reads = _bare(inner.with_only_columns(_every(expression), maintain_column_froms=True))
            reads._group_by_clauses = ()  # noqa: SLF001 - every row the inner select reads
            reads._having_criteria = ()  # noqa: SLF001
            found.append((name, reads.order_by(None).limit(None).offset(None).scalar_subquery()))
    return found


def shadow_of(statement: Select[Any]) -> tuple[list[str], Select[Any]] | None:
    """Return the shadow of a select: the organisations of the rows it would read.

    The shadow keeps the FROM, WHERE, order, limit and offset, so it reads the same rows. A
    grouped select reads every organisation per group; a select that aggregates without
    grouping, or reads distinct rows with a limit, reads every row it may count. ``None`` when
    the select reads no linked table.
    """
    expressions = _row_expressions(statement)
    if not expressions:
        return None
    names = [name for name, _ in expressions]
    if statement._group_by_clauses:  # noqa: SLF001 - no public accessor
        columns = [_every(expression) for _, expression in expressions]
        shadow = _bare(statement.with_only_columns(*columns, maintain_column_froms=True))
        return names, shadow.order_by(None).limit(None).offset(None)
    shadow = _bare(
        statement.with_only_columns(*(e for _, e in expressions), maintain_column_froms=True)
    )
    if _has_aggregate(statement) or statement._distinct:  # noqa: SLF001 - no public accessor
        shadow = shadow.order_by(None).limit(None).offset(None).distinct()
    return names, shadow


def _ids(value: Any) -> list[int]:
    """Return the organisation ids in one shadow value: an id, a comma-joined list or none."""
    if value is None:
        return []
    if isinstance(value, str):
        return [int(part) for part in value.split(",") if part]
    return [int(value)]


def _check(guard: TenantGuard, operation: str, found: Iterable[tuple[str, Any]]) -> None:
    """Refuse when one of the ``(table, organisation ids)`` pairs is not admitted."""
    for table, value in found:
        for organisation_id in _ids(value):
            if not guard.admits(organisation_id):
                _refuse(guard, table, operation)


def _refuse(guard: TenantGuard, table: str, operation: str) -> NoReturn:
    """Log the breach and raise ``tenant_boundary``."""
    log.warning(
        "tenancy.boundary", table=table, context=guard.context.kind.value, operation=operation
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
        _own_organisation(parent)
        .where(*(parent.c[t] == v for t, v in zip(link.targets, values, strict=True)))
        .limit(1),
    )
    return None if not rows or rows[0][0] is None else int(rows[0][0])


UNREADABLE = object()
"""A written value the lock cannot read (an SQL expression): refused in a tenant column."""


def _plain(value: Any, binds: Mapping[str, Any]) -> Any:
    """Return the literal behind a written value; ``UNREADABLE`` for an SQL expression.

    A bound value takes its value from ``binds`` (the statement's parameters) when it is
    filled there, as in ``values(group_id=bindparam("g"))`` run with ``{"g": 2}``.
    """
    if isinstance(value, BindParameter):
        return binds.get(value.key, value.effective_value)
    if isinstance(value, ColumnElement):
        return UNREADABLE
    return value


def _values(
    statement: Insert | Update, parameters: Any, binds: Any = None
) -> list[Mapping[str, Any]]:
    """Return the rows of values an insert or update writes, by column name.

    ``parameters`` are rows of column values (an insert's, an update's SET given at execute,
    an executemany's); ``binds`` the parameters that fill the bound values of ``.values()``,
    one row each. An upsert's ``SET`` counts too.
    """
    rows: list[Mapping[str, Any]] = []
    given = getattr(statement, "_values", None) or {}
    if given:
        for bound in _parameter_rows(binds) or [{}]:
            rows.append({_name(k): _plain(v, bound) for k, v in given.items()})
    for multi in getattr(statement, "_multi_values", ()) or ():
        for row in multi:
            if isinstance(row, Mapping):
                rows.append({_name(k): _plain(v, {}) for k, v in row.items()})
    upsert = getattr(statement, "_post_values_clause", None)  # ON CONFLICT DO UPDATE SET
    if sets := getattr(upsert, "update_values_to_set", None):
        rows.append({_name(k): _plain(v, {}) for k, v in sets})
    rows += _parameter_rows(parameters)
    return rows


def _parameter_rows(parameters: Any) -> list[Mapping[str, Any]]:
    """Return the parameters of a statement as a list of rows (one for a single execute)."""
    if isinstance(parameters, Mapping):
        return [dict(parameters)]
    if isinstance(parameters, Sequence) and not isinstance(parameters, str | bytes):
        return [dict(p) for p in parameters if isinstance(p, Mapping)]
    return []


def _name(key: Any) -> str:
    """Return the column name of a values key (a column or its name)."""
    return key.name if isinstance(key, Column) else str(getattr(key, "key", key))


def _check_values(
    session: Session, guard: TenantGuard, table: Table, rows: list[Mapping[str, Any]]
) -> None:
    """Refuse values that point at an organisation outside the context, or cannot be read."""
    links = TENANT_LINKS.get(table.name, ())
    found: list[tuple[str, int | None]] = []
    for row in rows:
        for link in links:
            if not all(c in row for c in link.columns):
                continue
            if any(row[c] is UNREADABLE for c in link.columns):
                _refuse(guard, table.name, "write")
            found.append((table.name, _organisation_of_value(session, link, row)))
    _check(guard, "write", found)


def _check_dml(
    session: Session, guard: TenantGuard, statement: Update | Delete, parameters: Any
) -> None:
    """Check the rows an update or delete hits and the organisation its values point at.

    With a list of parameter rows (an executemany, or an ORM bulk statement by primary key)
    the rows are hit one parameter row at a time.
    """
    table = statement.table
    if not isinstance(table, Table) or table.name not in TENANT_LINKS:
        return
    rows = _parameter_rows(parameters)
    many = not isinstance(parameters, Mapping) and bool(rows)
    keys = [c.name for c in table.primary_key.columns]
    for given in rows if many else [rows[0] if rows else {}]:
        hit = _own_organisation(table)
        if statement.whereclause is not None:
            hit = hit.where(statement.whereclause)
        elif many and all(k in given for k in keys):  # ORM bulk by primary key
            hit = hit.where(*(table.c[k] == given[k] for k in keys))
        found = _run(session, hit.distinct(), given or None)
        _check(guard, "write", ((table.name, value) for row in found for value in row))
    if isinstance(statement, Update):
        written = _values(statement, parameters, parameters)  # a key of a column is its SET
        _check_values(session, guard, table, written)


def _check_select(
    session: Session,
    guard: TenantGuard,
    statement: Select[Any] | CompoundSelect[Any],
    parameters: Any,
) -> None:
    """Run the shadow of a select and of every select it holds that reads on its own.

    Those are each part of a union, each subquery in its FROM and each nested select that
    correlates to nothing.
    """
    parts = statement.selects if isinstance(statement, CompoundSelect) else (statement,)
    given = parameters if isinstance(parameters, Mapping) else None
    for part in parts:
        if not isinstance(part, Select):
            continue
        for clause in part.get_final_froms():
            for inner in _subqueries(clause):
                _check_select(session, guard, inner, given)
        for nested in _uncorrelated(part):
            _check_select(session, guard, nested, given)
        shadow = shadow_of(part)
        if shadow is None:
            continue
        names, query = shadow
        rows = _run(session, query, given)
        _check(guard, "read", ((names[i], value) for row in rows for i, value in enumerate(row)))


@event.listens_for(Session, "do_orm_execute")
def _on_execute(state: ORMExecuteState) -> None:
    """Check a statement against the tenant guard before it runs."""
    guard = current_guard()
    if guard is None or guard.is_platform or state.execution_options.get(SHADOW_OPTION):
        return
    _resolve(state.session, guard)
    statement = state.statement
    if isinstance(statement, Select | CompoundSelect):
        _check_select(state.session, guard, statement, state.parameters)
    elif isinstance(statement, Update | Delete):
        _check_dml(state.session, guard, statement, state.parameters)
    elif isinstance(statement, Insert) and isinstance(statement.table, Table):
        if statement.select is not None and statement.table.name in TENANT_LINKS:
            _refuse(guard, statement.table.name, "write")  # rows from a select: not read here
        rows = _values(statement, state.parameters, state.parameters)
        _check_values(state.session, guard, statement.table, rows)
    elif isinstance(statement, TextClause | TextualSelect | FromStatement):
        _refuse(guard, "text", "read")  # what text SQL reads cannot be told: never under a guard


@event.listens_for(Session, "after_flush")
def _on_flush(session: Session, _context: UOWTransaction) -> None:
    """Check every row a flush wrote or deleted against the tenant guard.

    A new row by the organisation it points at; a changed or deleted row by the organisation
    it belonged to (a row loaded under ``platform_work()`` and changed outside it is caught
    here), and a changed row also by the one it points at now.
    """
    guard = current_guard()
    while guard is not None and guard.is_platform and guard.parent is not None:
        guard = guard.parent  # an autoflush inside platform_work() writes the request's rows
    if guard is None or guard.is_platform:
        return
    _resolve(session, guard)
    known: dict[tuple[str, tuple[Any, ...]], int | None] = {}

    def organisation(link: TenantLink, row: Mapping[str, Any]) -> int | None:
        key = (link.referred, tuple(row.get(c) for c in link.columns))
        if key not in known:  # one lookup per parent row per flush
            known[key] = _organisation_of_value(session, link, row)
        return known[key]

    for instance in [*session.new, *session.dirty, *session.deleted]:
        table = getattr(type(instance), "__table__", None)
        if not isinstance(table, Table):
            continue
        mapper = type(instance).__mapper__
        found: list[tuple[str, int | None]] = []
        for link in TENANT_LINKS.get(table.name, ()):
            keys = [mapper.get_property_by_column(table.c[c]).key for c in link.columns]
            histories = [get_history(instance, k) for k in keys]
            now = {c: getattr(instance, k) for c, k in zip(link.columns, keys, strict=True)}
            before = {
                c: (h.deleted[0] if h.deleted else getattr(instance, k))
                for c, k, h in zip(link.columns, keys, histories, strict=True)
            }
            if instance not in session.deleted:
                found.append((table.name, organisation(link, now)))
            if instance not in session.new and before != now or instance in session.deleted:
                found.append((table.name, organisation(link, before)))
        _check(guard, "write", found)
