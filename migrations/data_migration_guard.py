"""What an expand and a contract migration call around a long data step (ADR 0116 point 8).

Like every migration code it stands alone: plain SQL on ``data_migrations``, no import from
``app/`` (``tests/test_migrations_self_contained.py``).

    from migrations.data_migration_guard import refuse_while_pending, register_step

    # the expand migration of minor N, after it added what the step fills:
    def upgrade() -> None:
        ...
        register_step("backfill_example", "SELECT 1 FROM things WHERE new_column IS NULL")

    # the contract migration of a later minor, before it drops or tightens:
    def upgrade() -> None:
        refuse_while_pending("backfill_example")
        ...

``register_step`` writes the row: ``pending`` when its query finds a row to handle (the worker
then runs the step in batches), ``done`` when it finds none, which is every fresh database and
every installation that had nothing to fill. So one ``alembic upgrade`` through both migrations
passes on a fresh database, and stops on an installation whose data step is not finished.
``refuse_while_pending`` stops with ``data_migration_pending: <name>``; the host updater reports
the update as failed and rolls back, and the worker of the running version finishes the step. A
name without a row counts as pending: the expand migration was never run, so the step was never
prepared (an upgrade that jumps over the minor that introduced it must step through it).

``done`` is a recorded fact, not a re-check: a rollback to the previous image can write rows the
new column does not have. A contract migration that must not tighten over such rows passes the
same query to ``refuse_while_pending`` (``work_exists=``), which then refuses while it finds one.

Every migration of later minors calls this file, so a change to it changes what merged migrations
do: keep its behaviour stable (``tests/adapters/db/test_data_migrations.py`` pins it).
"""

import sqlalchemy as sa
from alembic import op

MAX_NAME_LENGTH = 64
"""The width of the column; SQLite would not enforce it."""
PENDING_CODE = "data_migration_pending"
"""The code the refusal carries, shown by the updater's log and the portal."""


def register_step(name: str, work_exists: str) -> None:
    """Write the row of a data step, once.

    Args:
        name: The step's stable name (at most 64 characters), as its class names it.
        work_exists: A ``SELECT`` that returns a row when the step has something to handle.
            It runs once, here, against the schema this migration has just changed. It is a
            literal of the migration, never built from input, and holds no ``:word`` (that
            would be read as a bind parameter).
    """
    if not 0 < len(name) <= MAX_NAME_LENGTH:
        raise ValueError(f"a data step's name is 1 to {MAX_NAME_LENGTH} characters, not {name!r}")
    connection = op.get_bind()
    pending = connection.execute(sa.text(work_exists)).first() is not None
    # Replaced, not kept: after a downgrade and upgrade of the expand migration the column is
    # empty again, so an old ``done`` would be a lie.
    connection.execute(
        sa.text(
            "INSERT OR REPLACE INTO data_migrations (name, state, done, error) "
            "VALUES (:name, :state, 0, '')"
        ),
        {"name": name, "state": "pending" if pending else "done"},
    )


def refuse_while_pending(*names: str, work_exists: str | None = None) -> None:
    """Raise ``RuntimeError("data_migration_pending: <name>")`` unless every name is done.

    Args:
        *names: The data migrations the contract step depends on.
        work_exists: The step's own query again (as in ``register_step``), only with exactly one
            name: the contract step then also refuses while a row is waiting, which catches
            rows written after the step was marked done (a rollback to the previous image).

    Raises:
        RuntimeError: Naming the first one that is not ``done``.
    """
    if work_exists is not None and len(names) != 1:
        raise ValueError("work_exists belongs to one step: give exactly one name")
    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT name FROM data_migrations WHERE state = 'done'"))
    done = {row[0] for row in rows}
    for name in names:
        if name not in done:
            raise RuntimeError(f"{PENDING_CODE}: {name}")
    if work_exists is not None and connection.execute(sa.text(work_exists)).first() is not None:
        raise RuntimeError(f"{PENDING_CODE}: {names[0]}")
