# 0141. An external PostgreSQL database, and more than one `web` replica

Status: proposed (2026-12-20), requested by the product owner on 2026-12-19 ("expect an external database instead of the embedded one"). Implements point 5 of ADR 0036. Amends ADR 0002 and the *Stack* line of `CLAUDE.md` ("Postgres is not a target", decided 2026-10-23). Partly built: steps 0 to 2 (see *Build status*); PostgreSQL runs in development and test, production refuses it until step 5.

## Context

ADR 0036 keeps one VM with SQLite while its triggers hold, names the triggers, and says the step beyond one VM is its own ADR. Since then the product owner has said an external database is expected, and the hosting choice (production on-premises on OpenShift, a VM with Compose second, an EU cloud for development and as a safety net) points the same way: a container platform without a persistent single-host volume, several `web` replicas, a database run by someone else with its own backup and failover.

What the code gives us:

- All SQL is behind `app/adapters/db/` (CLAUDE.md), the domain does not know the database, and the unit of work is the one way to write.
- Every writer takes one global write lock (`locked()`, `BEGIN IMMEDIATE`). A great deal of code relies on it for *select, then insert* pre-checks (skills, capacity pools, flows, credentials, reports, job claims). Under any other lock these checks race.
- The schema is SQLite-flavoured in a few places only: partial indexes (`sqlite_where`), `sqlite_autoincrement`, three `sqlite_insert` upserts (`app/adapters/db/rollup.py`, two in `app/adapters/db/uow.py`), integer predicates and integer defaults on booleans, and direct `sqlite3` users (`app/adapters/db/sealed.py`, `app/adapters/db/backup.py`, the configuration package). Backups are SQLite's backup API behind `DatabaseBackup` (ADR 0036 step 3c).
- `read()` opens a deferred transaction, which on SQLite in WAL mode is one snapshot for the whole request.
- Rate limit counters live in process memory; ADR 0036 made their storage a setting (`rate_limit_storage_uri`, class B).
- ADR 0036 point 4 now measures lock wait, hold time and busy timeouts on System status, so the decision to switch rests on numbers.

## Decision

**The database**

1. **PostgreSQL is added, SQLite stays.** One codebase, two dialects, chosen by `DATABASE_URL` (`sqlite+aiosqlite:` or `postgresql+asyncpg:`). SQLite remains the default and the single-VM shape. No third database. Supported PostgreSQL: the two newest major versions. This amends ADR 0002 and the *Stack* line of `CLAUDE.md`; the same pull request changes both.
2. **The write lock keeps its meaning.** On PostgreSQL `locked()` opens the transaction and, before the body runs, takes one transaction-scoped advisory lock (`pg_advisory_xact_lock(namespace, key)`, the two-integer form, both constants). Writers stay serialised database-wide, so no select-then-insert pre-check needs review, and replicas on other hosts share the lock because it lives in the database. The installation uses a database of its own (the namespace is a second guard, not the first). Finer locks (a row, or an advisory key per slot) are taken only when the *Database load* panel shows the single lock is the bottleneck; that is a later ADR with numbers.
3. **A waiting lock has limits.** Every transaction on PostgreSQL sets `lock_timeout` (it covers the advisory lock, and a timeout becomes `database_busy`, as today), `statement_timeout` and `idle_in_transaction_session_timeout`, so a hung replica cannot hold the one lock for every writer; the connections use TCP keepalives, so a dead peer releases it. The values are settings (below).
4. **Reads.** `read()` runs `REPEATABLE READ` on PostgreSQL, which gives a request the one snapshot SQLite gives it today. `locked()` stays `READ COMMITTED`: under the advisory lock each statement must see what the previous writer committed.
5. **Every writer goes through `locked()`.** The job queue and the CLI included; a test fails on a write path that opens a transaction outside `locked_session` (step 2). On SQLite a stray writer was serialised by the file lock; on PostgreSQL nothing would serialise it.
6. **Jobs.** Claims stay under the same lock; `FOR UPDATE SKIP LOCKED` is not needed at the load ADR 0036 names. Workers may run on any host.

**The schema**

7. **One portable schema.** Partial indexes are declared once through `partial_where()` (`app/adapters/db/types.py`), which gives both dialects the same predicate; booleans in predicates are `IS TRUE`, never `= 1`, and a boolean column's server default is `true` or `false`, never `1` or `0` (a test fails otherwise). A test compiles every table and index for the PostgreSQL dialect on every pull request, without a server (step 1). Compiling cannot see a function only SQLite has: creating the schema on a real server (step 2) found one, the `json_valid` check on `group_contact_center.attributes`, which is now created on SQLite only (`ddl_if`); on PostgreSQL the routing code that parses the value before it is stored is the guard. An existing SQLite database keeps the predicate its migration made (migration 0109 wrote `= 1`; it selects the same rows); migrations are never edited.
8. **Migrations.** The Alembic history stays what it is (SQLite-flavoured, never edited). A new PostgreSQL database is created from the models at the head revision and stamped (`python -m app.cli db-init`). From there every migration is written with portable Alembic operations, and its predicates and defaults follow point 7; CI applies each up and down on both databases (ADR 0116 expand/contract is unchanged). A migration that cannot be portable needs a reason in its PR. A test compares the schema the migration chain builds on SQLite with the models (Alembic `compare_metadata`), so a database made by `db-init` and one made by migrations cannot drift apart unseen (step 3).
9. **One home for the dialect.** The three `sqlite_insert` upserts become one portable helper in `app/adapters/db/`; step 3 is done when no `sqlalchemy.dialects.sqlite` import is left outside the engine and that helper.

**Running it**

10. **The database is a network peer.** For PostgreSQL: `DATABASE_URL` carries a password, so it is a class A secret with `DATABASE_URL_FILE` (ADR 0042 §9), masked on System status, in `settings list` and in `docs/settings.md`, and never in a log line or an error (driver errors are logged by class, as every other external error). TLS with certificate and host name checked (`verify-full`) is required for any host that is not the local machine, and `prod` refuses to start without it; there is no switch for it in the portal, and the CA comes from a file (class B). The runtime role has no superuser and no `CREATEROLE`; migrations may run as a separate owner role. Encryption of the database volume is the platform's, and the settings encryption key (`SETTINGS_ENCRYPTION_KEY`) never goes into the database. The sealed-storage rekey and the configuration package use `sqlite3` directly: on PostgreSQL they refuse with a clear error until step 5, they do not fail midway or write a plain file.
11. **Backup, restore and the retention promise.** For PostgreSQL the application does not copy the data: backups belong to the database service. That service becomes a processor of personal data, listed in `docs/dataflow.md`, and its backups, point-in-time recovery, WAL archives, read replicas and any logical dump hold personal data that `purge_pii` has already deleted from the live tables. So: the operator keeps backup and recovery retention at or below a bound the portal states (a class C setting, default 7 days, the existing one-day copy of SQLite is the lower bound); a restore re-runs the purges before the application serves again (ADR 0036 step 3c does this for SQLite); System status shows the retention it can read from the service and warns when it cannot; `database_backup(url)` says "backups by the database service", and the updater asks for the operator's confirmation instead of taking its own pre-update copy. `prod` refuses a PostgreSQL URL until this is built (step 5); `dev` and `test` may run before.
12. **More than one `web`.** Replicas run behind the proxy with **source-address affinity**, so each caller meets the same replica and its process-local rate-limit counters stay correct; no shared store is added. The affinity key is the client address the proxy has validated (`PROXY_TRUSTED_NETWORKS`, ADR 0129), never a raw `X-Forwarded-For`; behind an edge that does not pass the client address every caller looks the same, so such an edge needs the PROXY protocol before a second replica starts. A replica restart, scale-out or failover moves callers to empty counters, so for that period the effective limit is up to N times the configured one; the ceilings of ADR 0042 §7 are written for one process, and the runbook says so. The shared-store setting `rate_limit_storage_uri` stays (class B); a networked scheme needs its client package and its own ADR, because CLAUDE.md rules Redis out. Every other piece of process-local state is audited in step 4: the live-settings reloader (polls the database, safe), the call-page manifest cache (per process, safe), the security-event dedup windows, the diagnostic-mode state, the instance key of the address round trip, certificate and key files on the host volume (ADR 0065: a replica on another host needs its own copy or a secret-manager source, ADR 0133), the in-process load recorder (per process by design). Step 4 ends with a two-replica test, a forged `X-Forwarded-For` included.
13. **Dependencies.** One driver, `asyncpg` (Apache-2.0, the de-facto asyncio driver of SQLAlchemy), added in step 2 with its row in `docs/dependencies.md`; nothing else.
14. **CI and the lab.** From step 2 CI runs the contract tests (ADR 0036 step 3b, the unit-of-work and migration tests) and a two-connection race test over the unique-index paths (slots, flows, credentials, job claims, each through its writer's entry point) against a PostgreSQL service container as well; the verify stack gets a PostgreSQL profile. The minimum of `docs/threat-model.md` and `docs/dataflow.md` (the database as a network peer and processor, the backup flow, replicas and affinity) is written in step 2, the same pull request that makes PostgreSQL usable.

## Settings

| Key | Class | Default | Bounds | Permission | Note |
|---|---|---|---|---|---|
| `DATABASE_URL` | A (exists) | SQLite | scheme `sqlite+aiosqlite` or `postgresql+asyncpg` | n/a | Secret on PostgreSQL, also as `_FILE` (step 2) |
| `database_ssl_root_cert` | B | empty | readable file | n/a | The CA for `verify-full` (step 2) |
| `database_pool_size` | B | 10 | 1–100 | n/a | Tied to the host and the database's connection limit (step 2) |
| `database_lock_timeout_ms` | C platform | 5000 | 1000–60000 | `settings.platform.manage` | Today a constant of 5 s; applies to both dialects (step 2) |
| `database_statement_timeout_s` | C platform | 30 | 5–300 | `settings.platform.manage` | PostgreSQL only (step 2) |
| `database_idle_in_transaction_timeout_s` | C platform | 60 | 10–600 | `settings.platform.manage` | PostgreSQL only (step 2) |
| `database_backup_retention_days` | C platform | 7 | 1–35 | `settings.platform.manage` | The bound the operator keeps (step 5) |

Step 1 adds none of these; each is written into the registry by the step named. **Fixed on purpose:** the advisory lock namespace and key (they must be the same in every process), the supported-version rule, and `verify-full` (a protection is never switched off from the portal).

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed; `CLAUDE.md` and ADR 0002 amended | #1037 | merged |
| 1 | One portable schema: `partial_where()` for every partial index, boolean predicates as `IS TRUE`, boolean defaults as `true` and `false`, and `tests/adapters/db/test_postgresql_schema.py` compiling every table and index for PostgreSQL | #1037 | merged |
| 2 | The driver and the dialect: `asyncpg`, engine, `locked()` and `read()` by URL, the advisory lock and the three timeouts, `DATABASE_URL` as a secret and TLS, the settings of point 10 and 3, the writer-outside-`locked()` test, the contract and race tests against a PostgreSQL service container in CI, the minimum threat model and data flow; `prod` refuses PostgreSQL until step 5 | #1074 | merged |
| 3 | Migrations on both databases: `db-init` from the models at head, portable operations, up and down on both in CI, the `compare_metadata` test, one portable upsert helper, `sqlite_autoincrement` made portable, the SQLite-only maintenance (the `PRAGMA` calls of `maintenance.py`, the `rowid` in `rotation.py`) given a PostgreSQL branch | | planned |
| 4 | More than one `web`: the process-local state audit, affinity in the bundled proxy and the chart, a two-replica test on the verify stack | | planned |
| 5 | Backup, restore and retention by the database service in System status and the updater, the purge re-run after a restore; sealed-storage rekey and the configuration package for PostgreSQL; `prod` accepts PostgreSQL | | planned |
| 6 | Runbook, `docs/architecture.md`, the rest of `docs/dataflow.md` and `docs/threat-model.md`, the manual | | planned |

## Consequences

- An installation that needs it can run on a managed PostgreSQL with replicas; one that does not, changes nothing and keeps one file to back up.
- Two dialects cost CI time and discipline: every migration and query is tested on both from step 2.
- The global advisory lock caps write throughput at about what SQLite's lock gives today; that is far above the 2,000 bookings per working day of ADR 0036 and is measured on System status.
- Personal data now also lives in backups the application does not control; the retention bound, the purge after a restore and the processor entry in the data flow are what keep the promise of the privacy rules.
- The database is a network peer: its credentials, TLS and role are part of the security baseline from step 2.
