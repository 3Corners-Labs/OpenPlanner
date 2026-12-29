"""Upgrade and rollback proof of the services-and-flows train (ADR 0121 step 8, ADR 0116).

The train's migrations (0109 to 0115) run on a database that a pre-train image holds: the
upgrade fixture of ADR 0116 point 7 (groups, closures, bookings in every status with one purged,
pending jobs, a value of every class C and D setting, an identity provider, an API client, audit
events), taken back to 0108, the revision before the train. The proof, per the compatibility
matrix in ``docs/service-flows-compatibility.md``:

* upgrading changes no value of any row a pre-train table held, adds only nullable or defaulted
  columns to two pre-train tables (``bookings`` and ``slots``), and keeps the invariants of the
  upgrade matrix (personal data on live bookings only, every pending job claimable, every stored
  setting usable);
* downgrading back to 0108 gives the pre-train database back value for value, and upgrading
  again gives the same backfill;
* a downgrade is one transaction: a refusal on a record that only the gated paths write leaves
  the database at head with every row in it, never between revisions;
* the previous image (N-1) still reads and writes: every pre-train column keeps its type and
  never becomes stricter, and a row written with the pre-train columns only is stored, read and
  claimed by the current code.
"""

import asyncio
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.adapters.db.engine import create_engine
from app.adapters.db.gated_records import GatedRecords, write_gated_records
from app.adapters.db.seed import seed_demo
from app.adapters.db.upgrade_fixture import (
    FixtureState,
    compare_states,
    inspect_fixture,
    seed_upgrade_fixture,
)
from scripts.rollback_claim import claimed_by
from tests.support.database import ROOT, start_at
from tests.support.domain import NOW

PRE_TRAIN = "0108"
"""The revision before ADR 0121's first migration (0109): the schema of a pre-train image."""
TRAIN_TOUCHED = {"bookings", "slots"}
"""The only pre-train tables the train adds columns to; every other one is left as it was."""
AFTER_TRAIN_TOUCHED = {"admin_sessions", "alert_targets", "group_contact_center", "groups", "staff"}
"""Pre-train tables that a migration after the train adds a column to, by the same additive rule:
0116 (ADR 0123 step 7a) gives the group's contact-center routing its task kind, 0118
(ADR 0123 step 5c) gives the staff record its screen name, and 0120 (ADR 0123 step 6a) gives the
group the service's option next to the call page and widens one check (``AFTER_TRAIN_WIDENED``).
0135 (ADR 0158) gives the admin session the moment of its real login. 0137 (ADR 0162) gives
the alert target when it was asked and confirmed."""
AFTER_TRAIN_LOOSENED = {"api_clients": "organisation_id"}
"""The one column of each of these tables that a migration after the train lets be empty, and
nothing else: 0136 (ADR 0159) for the client that belongs to no organisation. The previous image
always writes a value."""
AFTER_TRAIN_WIDENED = {"groups": ("join_client", ("browser", "choice"), "embedded")}
"""The one check each of those tables has widened (never narrowed), as ``(column, the values it
allowed, the one value added)``: ``groups.join_client`` may now be ``embedded`` (0120). Every value
the previous image writes still meets it. The test builds both forms of the check from this, so
the exemption is exactly "the same constraint with one more allowed value" and nothing else."""
AFTER_TRAIN_COLUMNS = {
    "admin_sessions": "proven_at DATETIME",
    "alert_targets": "confirmed_at DATETIME | asked_at DATETIME | question_hash VARCHAR(64)",
    "group_contact_center": "task_kind VARCHAR(16) DEFAULT 'form' NOT NULL",
    "staff": "screen_name VARCHAR(40)",
    "groups": (
        "embedded_call_webex_option VARCHAR(16)"
        " | CONSTRAINT ck_groups_embedded_call_webex_option CHECK"
        " (embedded_call_webex_option IS NULL"
        " OR embedded_call_webex_option IN ('hidden', 'on_failure', 'always'))"
    ),
}
"""The parts each of those tables' definitions gains (``|`` separates two parts). The table is
rebuilt to add it, which may reorder its keys and checks, so the definitions are compared part
by part."""
LATER = NOW + timedelta(days=3650)
"""A moment after every pending job's ``run_at``, as the upgrade check claims."""
Rows = dict[str, list[tuple[object, ...]]]


def _columns(database: sqlite3.Connection, table: str) -> list[tuple[str, str, int, object]]:
    """Return ``(name, type, notnull, default)`` of every column of ``table``."""
    return [
        (row[1], row[2], row[3], row[4])
        for row in database.execute(f'PRAGMA table_info("{table}")')
    ]


def _tables(database: sqlite3.Connection) -> list[str]:
    """Return the data tables, without Alembic's and SQLite's own."""
    return [
        name
        for (name,) in database.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
            " AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version' ORDER BY name"
        )
    ]


def schema(path: Path) -> dict[str, list[tuple[str, str, int, object]]]:
    """Return the columns of every table of the database at ``path``."""
    with closing(sqlite3.connect(path)) as database:
        return {table: _columns(database, table) for table in _tables(database)}


def snapshot(path: Path, shape: dict[str, list[tuple[str, str, int, object]]]) -> Rows:
    """Return every row of the tables of ``shape``, with the columns of ``shape`` only.

    Rows are sorted on their text form, so a table that a migration copied (SQLite's way of
    changing a table) compares equal whatever order the copy stored them in.
    """
    with closing(sqlite3.connect(path)) as database:
        found = {}
        for table, columns in shape.items():
            names = ", ".join(f'"{name}"' for name, *_ in columns)
            rows = database.execute(f'SELECT {names} FROM "{table}"').fetchall()  # noqa: S608
            found[table] = sorted(rows, key=repr)
    return found


def revision(path: Path) -> str:
    """Return the Alembic revision of the database at ``path``."""
    with closing(sqlite3.connect(path)) as database:
        return str(database.execute("SELECT version_num FROM alembic_version").fetchone()[0])


async def _seed(url: str) -> None:
    """Write the upgrade fixture with the current code, as a release does."""
    engine = create_engine(url)
    try:
        await seed_upgrade_fixture(engine, NOW, b"k" * 32, version="0.5.1", commit="pretrain")
    finally:
        await engine.dispose()


@pytest.fixture(scope="module")
def pre_train_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return a database at 0108 holding the upgrade fixture: what a pre-train image holds.

    The fixture is written at head (the seed speaks the current schema) and taken back to 0108;
    the downgrade removes what the train added, so what is left is a pre-train database. Made
    once per module; every test works on its own copy.
    """
    path = tmp_path_factory.mktemp("pre-train") / "template.db"
    with pytest.MonkeyPatch.context() as scoped:
        scoped.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{path}")
        scoped.setenv("ENVIRONMENT", "dev")
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        start_at(config, "head")
        asyncio.run(_seed(f"sqlite+aiosqlite:///{path}"))
        command.downgrade(config, PRE_TRAIN)
    with closing(sqlite3.connect(path)) as database:
        database.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    assert revision(path) == PRE_TRAIN
    return path


@pytest.fixture
def pre_train(alembic_config: Config, tmp_path: Path, pre_train_template: Path) -> Path:
    """Return a copy of the pre-train database, where ``alembic_config`` migrates."""
    path = tmp_path / "migrate.db"
    shutil.copyfile(pre_train_template, path)
    return path


@pytest.fixture
def pre_train_shape(pre_train: Path) -> dict[str, list[tuple[str, str, int, object]]]:
    """Return the schema of the pre-train database."""
    return schema(pre_train)


def _state(path: Path) -> FixtureState:
    """Return the upgrade matrix's reading of the database at ``path``."""
    return asyncio.run(inspect_fixture(f"sqlite+aiosqlite:///{path}", LATER))


def test_the_pre_train_fixture_holds_every_kind_of_row(pre_train: Path) -> None:
    rows = snapshot(pre_train, schema(pre_train))

    for table in ("organisations", "groups", "schedule_rules", "slots", "bookings", "jobs"):
        assert rows[table], table
    for table in ("organisation_settings", "platform_settings", "closures", "audit_events"):
        assert rows[table], table
    assert "service_flows" not in rows  # the train's tables are gone at 0108


def test_upgrading_keeps_every_pre_train_value_and_the_matrix_invariants(
    alembic_config: Config,
    pre_train: Path,
    pre_train_shape: dict[str, list[tuple[str, str, int, object]]],
) -> None:
    before_rows = snapshot(pre_train, pre_train_shape)
    before = _state(pre_train)

    command.upgrade(alembic_config, "head")

    assert snapshot(pre_train, pre_train_shape) == before_rows
    after = _state(pre_train)
    assert compare_states(before, after) == []
    assert after.pending_jobs == before.pending_jobs > 0
    assert after.settings_unusable == []


def test_every_pre_train_booking_and_slot_reads_as_legacy_after_the_upgrade(
    alembic_config: Config, pre_train: Path
) -> None:
    command.upgrade(alembic_config, "head")

    with closing(sqlite3.connect(pre_train)) as database:
        flows = database.execute(
            "SELECT COUNT(*) FROM bookings WHERE flow_id IS NOT NULL OR flow_revision IS NOT NULL"
        ).fetchone()
        pooled = database.execute(
            "SELECT COUNT(*) FROM slots"
            " WHERE capacity_pool_id IS NOT NULL OR occupied_until IS NOT NULL"
        ).fetchone()
        groups = database.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
        legacy_pools = database.execute(
            "SELECT COUNT(DISTINCT group_id) FROM capacity_pools WHERE mode = 'legacy_group'"
        ).fetchone()[0]
        requests = database.execute("SELECT COUNT(*) FROM service_requests").fetchone()
    assert flows == (0,)  # NULL: the service's default flow for the booking's path
    assert pooled == (0,)  # every slot is a legacy slot
    assert legacy_pools == groups  # one legacy pool per service, nothing shared
    assert requests == (0,)  # no request is invented for an old booking


def test_downgrading_gives_the_pre_train_database_back_and_upgrading_again_the_same_backfill(
    alembic_config: Config,
    pre_train: Path,
    pre_train_shape: dict[str, list[tuple[str, str, int, object]]],
) -> None:
    before_rows = snapshot(pre_train, pre_train_shape)
    command.upgrade(alembic_config, "head")
    # The backfill stamps a revision with the moment of the migration; everything else repeats.
    head_shape = {
        table: [column for column in columns if column[0] != "published_at"]
        for table, columns in schema(pre_train).items()
    }
    first = snapshot(pre_train, head_shape)

    command.downgrade(alembic_config, PRE_TRAIN)

    assert schema(pre_train) == pre_train_shape
    assert snapshot(pre_train, pre_train_shape) == before_rows
    command.upgrade(alembic_config, "head")
    assert snapshot(pre_train, head_shape) == first


def test_the_train_changes_only_bookings_and_slots_of_the_pre_train_tables_and_only_additively(
    alembic_config: Config,
    pre_train: Path,
    pre_train_shape: dict[str, list[tuple[str, str, int, object]]],
) -> None:
    command.upgrade(alembic_config, "head")
    head = schema(pre_train)

    changed = {table for table, columns in pre_train_shape.items() if head[table] != columns}
    assert changed == TRAIN_TOUCHED | AFTER_TRAIN_TOUCHED | AFTER_TRAIN_LOOSENED.keys()
    for table, columns in pre_train_shape.items():
        old = {name: (kind, notnull, default) for name, kind, notnull, default in columns}
        now = {name: (kind, notnull, default) for name, kind, notnull, default in head[table]}
        for name, before in old.items():
            kind, notnull, default = before
            if AFTER_TRAIN_LOOSENED.get(table) == name:
                assert notnull, f"{table}.{name} could be empty already"
                before = (kind, 0, default)
            assert now[name] == before, f"{table}.{name} changed"
        for name in now.keys() - old.keys():
            _, notnull, default = now[name]
            assert not notnull or default is not None, f"{table}.{name} needs a value"


def _split(line: str) -> list[str]:
    """Split ``line`` at the ``", "`` outside brackets, so an ``IN (...)`` list stays whole."""
    parts, depth, start = [], 0, 0
    for at, char in enumerate(line):
        depth += (char == "(") - (char == ")")
        if depth == 0 and line.startswith(", ", at):
            parts.append(line[start:at])
            start = at + 2
    return [*parts, line[start:]]


def _parts(definition: str) -> list[str]:
    """Return the parts of a table's definition (columns, keys, checks), sorted, without commas.

    A column that SQLite appends in place (``ALTER TABLE ... ADD COLUMN``) lands on the line of the
    column before it, so a line is split at ``", "`` too, outside brackets; both sides are split
    the same way.
    """
    return sorted(
        part.strip().rstrip(",").strip()
        for line in definition.splitlines()
        for part in _split(line)
        if part.strip().rstrip(",").strip()
    )


def _in_check(column: str, values: tuple[str, ...]) -> str:
    """Return the text of the check ``column IN (...)`` for ``values``."""
    return f"{column} IN ({', '.join(repr(value) for value in values)})"


def _indexes(path: Path, tables: set[str]) -> dict[str, str]:
    """Return the SQL of every index on ``tables``, by name."""
    with closing(sqlite3.connect(path)) as database:
        return {
            name: str(sql)
            for name, table, sql in database.execute(
                "SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'index'"
                " AND sql IS NOT NULL"
            )
            if table in tables
        }


def test_no_index_or_constraint_of_a_pre_train_table_becomes_stricter(
    alembic_config: Config,
    pre_train: Path,
    pre_train_shape: dict[str, list[tuple[str, str, int, object]]],
) -> None:
    tables = set(pre_train_shape)
    before = _indexes(pre_train, tables)
    with closing(sqlite3.connect(pre_train)) as database:
        definitions = dict(
            database.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'")
        )

    command.upgrade(alembic_config, "head")

    after = _indexes(pre_train, tables)
    changed = {name for name in before if after.get(name) != before[name]}
    added_unique = {name for name in after.keys() - before.keys() if "UNIQUE" in after[name]}
    # The legacy key gains "AND capacity_pool_id IS NULL", which every pre-train row and every
    # row the previous image writes meets: exactly as strict for it. The pool key holds only
    # rows with a pool, which the previous image never writes.
    assert changed == {"uq_slots_group_start_scheduled"}
    assert after["uq_slots_group_start_scheduled"].endswith("AND capacity_pool_id IS NULL")
    assert added_unique == {"uq_slots_pool"}
    assert after["uq_slots_pool"].endswith("WHERE capacity_pool_id IS NOT NULL")
    with closing(sqlite3.connect(pre_train)) as database:
        now = dict(database.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'"))
    untouched = tables - {"bookings", "slots"} - AFTER_TRAIN_TOUCHED - AFTER_TRAIN_LOOSENED.keys()
    for table in untouched:
        assert now[table] == definitions[table], table  # checks and keys untouched
    for table, column in AFTER_TRAIN_LOOSENED.items():
        loosened = definitions[table].replace(f"{column} INTEGER NOT NULL", f"{column} INTEGER")
        assert _parts(now[table]) == _parts(loosened), table
    for table, added in AFTER_TRAIN_COLUMNS.items():
        text = definitions[table]
        if table in AFTER_TRAIN_WIDENED:
            column, allowed, added_value = AFTER_TRAIN_WIDENED[table]
            narrow = _in_check(column, allowed)
            assert narrow in text, table
            text = text.replace(narrow, _in_check(column, (*allowed, added_value)))
        # every column, key and check as it was (a widened one as widened), plus what was added
        assert _parts(now[table]) == sorted([*_parts(text), *_parts(added.replace(" | ", ", "))])


def test_the_previous_image_writes_and_the_current_code_reads_and_claims_it(
    alembic_config: Config, pre_train: Path
) -> None:
    command.upgrade(alembic_config, "head")
    before = _state(pre_train)
    with closing(sqlite3.connect(pre_train)) as database:
        group = database.execute("SELECT id FROM groups ORDER BY id LIMIT 1").fetchone()[0]
        # Exactly the columns the pre-train schema has: what the previous image inserts.
        slot = database.execute(
            'INSERT INTO slots (group_id, start, "end", capacity_snapshot, kind)'
            " VALUES (?, '2030-01-07 08:07:00.000000', '2030-01-07 08:37:00.000000', 1,"
            " 'scheduled')",
            (group,),
        ).lastrowid
        booking = database.execute(
            "INSERT INTO bookings (slot_id, group_id, status, locale, management_token_hash,"
            " management_token_salt, public_ref, created_at, consents, first_name, last_name,"
            " email) VALUES (?, ?, 'confirmed', 'nl', 'h-n1', 's-n1', 'n-1-ref',"
            " '2030-01-01 08:00:00.000000', '', 'Voorbeeld', 'Deelnemer', 'n1@example.org')",
            (slot, group),
        ).lastrowid
        database.execute(
            "INSERT INTO jobs (type, booking_id, run_at, status, attempts, pinned_start)"
            " VALUES ('purge_pii', ?, '2030-01-08 08:37:00.000000', 'pending', 0, NULL)",
            (booking,),
        )
        database.commit()

    after = _state(pre_train)

    assert after.live_with_data == before.live_with_data + 1
    assert after.pending_jobs == after.claimable_jobs == before.pending_jobs + 1
    assert after.live_without_data == after.purged_with_data == 0


PREVIOUS_RELEASE = "v0.6.0"
"""The previous supported release: the first with an upgrade fixture (ADR 0116 point 7)."""


def _previous_release_code(target: Path) -> Path:
    """Extract the previous release's ``app`` package into ``target``; skip without its tag."""
    found = subprocess.run(  # noqa: S603
        ["git", "archive", PREVIOUS_RELEASE, "app"],  # noqa: S607
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if found.returncode:
        pytest.skip(f"the tag {PREVIOUS_RELEASE} is not in this checkout")
    with tarfile.open(fileobj=io.BytesIO(found.stdout)) as archive:
        archive.extractall(target, filter="data")
    return target


def _run_previous_release(code: Path, *arguments: str) -> object:
    """Run ``scripts/rollback_claim.py`` with the previous release's code first on the path."""
    found = subprocess.run(  # noqa: S603
        [sys.executable, str(ROOT / "scripts" / "rollback_claim.py"), *arguments],
        cwd=code,
        env={**os.environ, "PYTHONPATH": str(code)},
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(found.stdout)


def test_the_previous_releases_own_claim_is_safe_on_the_expanded_schema(
    alembic_config: Config, pre_train: Path, tmp_path: Path
) -> None:
    """G43, the claim half of A30, at the database: the old code's own claim, the new code reads.

    The previous release's ``claim_booking`` (the one conditional update of its own queue) runs
    on the database the current code expanded and wrote the gated records on. It claims a
    booking it wrote itself once, refuses a second claim of it, and refuses the booking whose
    work the current code already holds; the current code then reads the claim back and no
    other row changes.
    """
    code = _previous_release_code(tmp_path / "previous")
    command.upgrade(alembic_config, "head")
    url = f"sqlite+aiosqlite:///{pre_train}"
    records = asyncio.run(_gated_records(url))
    with closing(sqlite3.connect(pre_train)) as database:
        group = database.execute("SELECT id FROM groups ORDER BY id LIMIT 1").fetchone()[0]
        written = _previous_image_booking(database, group, "n2")
    before_rows = snapshot(pre_train, schema(pre_train))
    held_by = _holders(pre_train, [records.pool_booking])

    found = _run_previous_release(
        code, "claim", url, "previous-image", str(written), str(written), str(records.pool_booking)
    )

    assert isinstance(found, dict)
    assert str(code) in found["code"]  # the release's own app package ran, not this checkout's
    assert found["claimed"] == [True, False, False]  # once; not twice; not work already held
    assert _holders(pre_train, [written, records.pool_booking]) == {
        written: "previous-image",
        records.pool_booking: held_by[records.pool_booking],
    }
    after_rows = snapshot(pre_train, schema(pre_train))
    changed = {t for t in after_rows if after_rows[t] != before_rows[t]}
    assert changed == {"bookings"}  # nothing else moved: no work item, request or pool slot
    assert len(after_rows["work_items"]) == len(before_rows["work_items"])
    # The current code reads the previous release's claim back (and the work it held is intact).
    assert asyncio.run(claimed_by(url, [written])) == {written: "previous-image"}


async def _gated_records(url: str) -> GatedRecords:
    """Write the gated records with the current code on the database at ``url``."""
    engine = create_engine(url)
    try:
        await seed_demo(engine)
        return await write_gated_records(engine, NOW, b"k" * 32)
    finally:
        await engine.dispose()


def _previous_image_booking(database: sqlite3.Connection, group: int, name: str) -> int:
    """Insert a confirmed booking with the pre-train columns only; return its id."""
    slot = database.execute(
        'INSERT INTO slots (group_id, start, "end", capacity_snapshot, kind)'
        " VALUES (?, '2030-01-09 08:07:00.000000', '2030-01-09 08:37:00.000000', 1, 'scheduled')",
        (group,),
    ).lastrowid
    booking = database.execute(
        "INSERT INTO bookings (slot_id, group_id, status, locale, management_token_hash,"
        " management_token_salt, public_ref, created_at, consents, first_name, last_name, email)"
        " VALUES (?, ?, 'confirmed', 'nl', ?, ?, ?, '2030-01-01 08:00:00.000000', '',"
        " 'Voorbeeld', 'Deelnemer', 'n2@example.org')",
        (slot, group, f"h-{name}", f"s-{name}", f"{name}-ref"),
    ).lastrowid
    database.commit()
    return int(booking or 0)


def _holders(path: Path, bookings: list[int]) -> dict[int, str | None]:
    """Return ``claimed_by`` of each booking, read straight from the table."""
    with closing(sqlite3.connect(path)) as database:
        return {
            booking: database.execute(
                "SELECT claimed_by FROM bookings WHERE id = ?", (booking,)
            ).fetchone()[0]
            for booking in bookings
        }


@pytest.fixture
def at_head_with_gated_records(
    alembic_config: Config,
    pre_train: Path,
    pre_train_shape: dict[str, list[tuple[str, str, int, object]]],
) -> Path:
    """Return the database at head holding records only the gated paths write.

    A pool slot (0111 refuses on it) and a request with started work but no personal data
    (0113 and 0114 pass it, so a downgrade that was not one transaction would drop it before
    0111 refuses). ``pre_train_shape`` is taken first, while the database is still at 0108.
    """
    command.upgrade(alembic_config, "head")
    with closing(sqlite3.connect(pre_train)) as database:
        group, organisation = database.execute(
            "SELECT id, organisation_id FROM groups ORDER BY id LIMIT 1"
        ).fetchone()
        pool = database.execute(
            "INSERT INTO capacity_pools (organisation_id, name, mode, code, timezone)"
            " VALUES (?, 'Matrix', 'counted', 'matrix', 'Europe/Amsterdam')",
            (organisation,),
        ).lastrowid
        database.execute(
            'INSERT INTO slots (group_id, start, "end", capacity_snapshot, kind,'
            " capacity_pool_id, occupied_until) VALUES (?, '2030-02-02 08:00:00.000000',"
            " '2030-02-02 08:30:00.000000', 1, 'scheduled', ?, '2030-02-02 08:35:00.000000')",
            (group, pool),
        )
        flow, revision_ = database.execute(
            "SELECT id, current_revision FROM service_flows WHERE group_id = ? LIMIT 1", (group,)
        ).fetchone()
        request = database.execute(
            "INSERT INTO service_requests (organisation_id, group_id, flow_id, flow_revision,"
            " intake, handling, created_at, watchdog_at) VALUES (?, ?, ?, ?, 'on_demand',"
            " 'in_progress', '2030-02-02 08:00:00.000000', '2030-02-03 08:00:00.000000')",
            (organisation, group, flow, revision_),
        ).lastrowid
        database.execute(
            "INSERT INTO work_items (request_id, state, assigned_at)"
            " VALUES (?, 'in_progress', '2030-02-02 08:01:00.000000')",
            (request,),
        )
        database.commit()
    return pre_train


def test_a_refused_downgrade_leaves_the_database_at_head_with_every_row(
    alembic_config: Config, at_head_with_gated_records: Path
) -> None:
    path = at_head_with_gated_records
    head = revision(path)
    rows = snapshot(path, schema(path))

    # 0115 to 0112 go down first, 0111 then refuses: the whole run is rolled back.
    with pytest.raises(RuntimeError, match="pool slots exist"):
        command.downgrade(alembic_config, PRE_TRAIN)

    assert revision(path) == head
    assert snapshot(path, schema(path)) == rows
    with closing(sqlite3.connect(path)) as database:
        assert database.execute("SELECT COUNT(*) FROM work_items").fetchone() == (1,)
