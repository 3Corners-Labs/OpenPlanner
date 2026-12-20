# 0141. An external PostgreSQL database, and more than one `web` replica

Status: proposed (2026-12-20), requested by the product owner on 2026-12-19 ("expect an external database instead of the embedded one"). Implements point 5 of ADR 0036. Amends ADR 0002 and the *Stack* line of `CLAUDE.md` ("Postgres is not a target", decided 2026-10-23). Partly built: step 1 only (see *Build status*).

## Context

ADR 0036 keeps one VM with SQLite while its triggers hold, names the triggers, and says the step beyond one VM is its own ADR. Since then the product owner has said an external database is expected, and the hosting choice (production on-premises on OpenShift, a VM with Compose second, an EU cloud for development and as a safety net) points the same way: a container platform without a persistent single-host volume, several `web` replicas, a database run by someone else with its own backup and failover.

What the code gives us:

- All SQL is behind `app/adapters/db/` (CLAUDE.md), the domain does not know the database, and the unit of work is the one way to write.
- Every writer takes one global write lock (`locked()`, `BEGIN IMMEDIATE`). A great deal of code relies on it for *select, then insert* pre-checks (skills, capacity pools, flows, credentials, reports, job claims). Under any other lock these checks race.
- The schema is SQLite-flavoured in a few places only: partial indexes (`sqlite_where`), `sqlite_autoincrement`, one `on_conflict` upsert (`app/adapters/db/rollup.py`), integer predicates on booleans, and two direct `sqlite3` users (`app/adapters/db/sealed.py`, the configuration package). Backups are SQLite's backup API behind `DatabaseBackup` (ADR 0036 step 3c).
- Rate limit counters live in process memory; ADR 0036 made their storage a setting.
- ADR 0036 point 4 now measures lock wait, hold time and busy timeouts on System status, so the decision to switch rests on numbers.

## Decision

1. **PostgreSQL is added, SQLite stays.** One codebase, two dialects, chosen by `DATABASE_URL` (`sqlite+aiosqlite:` or `postgresql+asyncpg:`). SQLite remains the default and the single-VM shape. No third database. Supported PostgreSQL: the two newest major versions. This amends ADR 0002 and the *Stack* line of `CLAUDE.md`; the same pull request changes both.
2. **The write lock keeps its meaning.** On PostgreSQL `locked()` opens the transaction and takes one transaction-scoped advisory lock (`pg_advisory_xact_lock`, one fixed key) before the body runs. Writers stay serialised database-wide, so no select-then-insert pre-check needs review, and replicas on other hosts share the lock because it lives in the database. A lock that is not obtained within the lock timeout becomes `database_busy`, as today. Finer locks (a row or an advisory key per slot) are taken only when the *Database load* panel shows the single lock is the bottleneck; that is a later ADR with numbers, not a guess.
3. **Reads are not locked.** PostgreSQL's default `READ COMMITTED` is enough: everything that decides on what it read is in a write transaction behind the lock.
4. **Jobs.** Claims stay under the same lock; `FOR UPDATE SKIP LOCKED` is not needed at the load ADR 0036 names. Workers may run on any host.
5. **One portable schema.** Partial indexes are declared once through `partial_where()` (`app/adapters/db/types.py`), which gives both dialects the same predicate; booleans in predicates are `IS TRUE`, never `= 1`. A test compiles every table and index for the PostgreSQL dialect on every pull request, without a server (step 1).
6. **Migrations.** The Alembic history stays what it is (SQLite-flavoured, never edited). A new PostgreSQL database is created from the models at the head revision and stamped (`python -m app.cli db-init`); from there every migration is written with portable Alembic operations and CI applies it up and down on both databases (ADR 0116 expand/contract is unchanged). A migration that cannot be portable needs a reason in its PR.
7. **Backup and restore.** For PostgreSQL the application does not copy the data itself: backups belong to the database service (managed backups, point-in-time recovery). `database_backup(url)` returns a backup that says so: System status shows "backups by the database service", the updater asks for the operator's confirmation instead of taking its own pre-update copy, and the runbook says which restore point to use (ADR 0036 step 3c is the seam). The configuration package and the sealed-storage rekey stay SQLite files of their own or get a PostgreSQL form in step 5.
8. **More than one `web`.** Replicas run behind the proxy with **source-address affinity**, so each caller meets the same replica and its process-local rate-limit counters stay correct; no shared store is added. A shared store (a Redis or Memcached scheme of the `limits` library) needs its own ADR because CLAUDE.md rules Redis out; it is only for an edge that cannot keep affinity. Every other piece of process-local state is audited in step 4: the live-settings reloader (polls the database, safe), the call-page manifest cache (per process, safe), the instance key of the address round trip, certificate and key files on the host volume (ADR 0065: a replica on another host needs its own copy or a secret-manager source, ADR 0133), the in-process load recorder (per process by design).
9. **Dependencies.** One driver, `asyncpg` (Apache-2.0, the de-facto asyncio driver of SQLAlchemy), added in step 2 with its row in `docs/dependencies.md`; nothing else.
10. **CI and the lab.** From step 2 CI runs the contract tests (ADR 0036 step 3b, the unit-of-work and migration tests) against a PostgreSQL service container as well; the verify stack gets a PostgreSQL profile.

## Settings

Step 1 adds none. Planned for step 2, each to be listed in that step's PR with its class and bounds: the pool size (class B, tied to the host), and the lock timeout (today a constant of 5 s; class B or C by the rule of ADR 0042 when it becomes tunable). `DATABASE_URL` is class A already. **Fixed on purpose:** the advisory lock key (one constant; it must be the same in every process) and the supported-version rule.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed; `CLAUDE.md` and ADR 0002 amended | #TBD | merged |
| 1 | One portable schema: `partial_where()` for every partial index, boolean predicates as `IS TRUE`, and `tests/adapters/db/test_postgresql_schema.py` compiling every table and index for PostgreSQL | #TBD | merged |
| 2 | The driver and the dialect: `asyncpg`, engine and `locked()` by URL, the advisory lock, `database_busy` on its timeout, pool setting; the contract tests against a PostgreSQL service container in CI | | planned |
| 3 | Migrations on both databases: `db-init` from the models at head, portable operations, up and down on both in CI; the upsert and `sqlite_autoincrement` made portable | | planned |
| 4 | More than one `web`: the process-local state audit, affinity in the bundled proxy and the chart, a two-replica test on the verify stack | | planned |
| 5 | Backup and restore by the database service in System status and the updater; sealed-storage rekey and the configuration package for PostgreSQL | | planned |
| 6 | Runbook, `docs/architecture.md`, `docs/dataflow.md`, `docs/threat-model.md`, the manual and `docs/dependencies.md` | | planned |

## Consequences

- An installation that needs it can run on a managed PostgreSQL with replicas; one that does not, changes nothing and keeps one file to back up.
- Two dialects cost CI time and discipline: every migration and query is tested on both from step 2.
- The global advisory lock caps write throughput at about what SQLite's lock gives today; that is far above the 2,000 bookings per working day of ADR 0036 and is measured on System status.
- The threat model gains the database as a network peer (credentials, TLS to the database, the connection string as a class A secret) in step 6; the rate-limit counters stay in memory.
