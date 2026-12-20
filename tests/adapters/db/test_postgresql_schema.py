"""The schema declares itself for PostgreSQL as well as for SQLite (ADR 0141 step 1).

No server is needed: the DDL of every table and index is compiled for the PostgreSQL dialect.
What cannot be written for it fails here, in the pull request that adds it, not on the day an
installation moves to an external database.
"""

import pytest
from sqlalchemy import Index, Table
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateIndex, CreateTable

from app.adapters.db.base import Base
from app.adapters.db.types import partial_where

TABLES = sorted(Base.metadata.sorted_tables, key=lambda table: table.name)
PARTIAL = [
    (table, index)
    for table in TABLES
    for index in sorted(table.indexes, key=lambda i: i.name or "")
    if index.dialect_options["sqlite"]["where"] is not None
]


@pytest.mark.parametrize("table", TABLES, ids=lambda table: table.name)
def test_every_table_compiles_for_postgresql(table: Table) -> None:
    ddl = str(CreateTable(table).compile(dialect=postgresql.dialect()))

    assert ddl.startswith("\nCREATE TABLE ")


@pytest.mark.parametrize(
    ("table", "index"), PARTIAL, ids=lambda part: getattr(part, "name", None) or "table"
)
def test_a_partial_index_is_partial_on_both_databases(table: Table, index: Index) -> None:
    sqlite_ddl = str(CreateIndex(index).compile(dialect=sqlite.dialect()))
    postgres_ddl = str(CreateIndex(index).compile(dialect=postgresql.dialect()))

    assert " WHERE " in sqlite_ddl
    assert postgres_ddl.split(" WHERE ")[1:] == sqlite_ddl.split(" WHERE ")[1:]


def test_no_partial_index_names_a_boolean_by_a_number() -> None:
    """PostgreSQL refuses ``boolean = 1``; ``IS TRUE`` reads the same on both."""
    for _, index in PARTIAL:
        where = str(index.dialect_options["sqlite"]["where"])
        assert " = 1" not in where, index.name
        assert " = 0" not in where, index.name


def test_the_helper_gives_both_dialects_the_same_predicate() -> None:
    options = partial_where("code IS NOT NULL")

    assert str(options["sqlite_where"]) == str(options["postgresql_where"]) == "code IS NOT NULL"
