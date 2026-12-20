# 0036. Scaling envelope, and the path beyond one VM

Status: accepted (2026-12-19). Confirms the decision of 2026-10-23 (SQLite, no Postgres) for
now and states when and how it would be revisited. Points 1 to 4 are built (see *Build status*);
point 5 is by design not decided here: it becomes its own ADR when a trigger of point 2 holds. On
2026-12-19 the product owner said an external database instead of the embedded one is expected;
that ADR is the next one to write (backlog SC-6) and merges with its first build step (ADR 0119).
Note (2026-11-01 review): §1 restates the decision in force (ADR 0002, CLAUDE.md: SQLite, no
Postgres) and §2 only names triggers.

## Context

OpenPlanner runs on one VM: `proxy`, `web` and `worker` containers sharing one SQLite database
in WAL mode (ADR 0002, 0030). The design target is about 80 bookings per working day, and the
HANDOVER asks for 99.5 % availability during office hours.

Within that, the current shape has room:

- SQLite in WAL mode serves concurrent readers without blocking; writers take
  `BEGIN IMMEDIATE` and wait up to 5 s (`busy_timeout`). Booking writes are a few rows each.
- More worker processes can already run on the same host: jobs are claimed under the write
  lock, and a claim older than 10 minutes is taken over.
- One installation already serves many organisations and groups (multitenant through the
  authorisation matrix, ADR 0014).

Beyond one VM it does not scale today, and architects reviewing the system ask what would
change:

- SQLite is a file on one host; a second `web` on another host cannot share it.
- The rate limiter keeps its counters in process memory (`app/web/protection.py`), so two `web`
  processes would each allow the full limit.
- Backups and the updater's restore use SQLite's backup API (ADR 0029).
- The write lock (`BEGIN IMMEDIATE`) and one partial index are SQLite-specific; both live in
  `app/adapters/db/` only.

## Decision

1. **Stay on one VM with SQLite** while the load and availability targets hold. Scale
   vertically (CPU, memory, faster disk) first. This keeps the operational burden at one
   container host, which matters for the clients' own operations teams (O7).
2. **Name the triggers.** The step beyond one VM is taken, through its own ADR, when one of
   these is true:
   - sustained load above 2,000 bookings per working day, or p95 booking latency above 1 s;
   - `database is locked` errors (busy timeout reached) in production;
   - an availability requirement above what one VM with a tested restore can deliver
     (recovery time objective under 15 minutes, or availability outside office hours);
   - a client that requires hosting on their managed Postgres or on a container platform
     without persistent single-host volumes.
3. **Keep the seams ready, without switching.** Three small changes so that the step is a
   contained adapter change, not a redesign:
   - the rate limiter's storage becomes a setting (`RATE_LIMIT_STORAGE_URI`, default
     `memory://`), so a shared store can be configured when there is more than one `web`;
   - the write lock is reached only through the unit of work; the SQLite form stays in
     `engine.py`, and a contract test states the guarantee (no double booking of the last
     place) without naming SQLite;
   - backup and restore go through one interface in `app/adapters/db/backup.py`, so another
     database can bring its own.
4. **Measure.** Web and worker log the duration of booking transactions and lock waits (no
   PII), and the count of busy-timeout errors is visible, so the triggers above are observed
   rather than guessed.
5. **What the step would be** (for the future ADR, not decided now): Postgres with
   `SELECT … FOR UPDATE` on the slot and `FOR UPDATE SKIP LOCKED` for job claims; two or more
   `web` replicas behind the proxy; workers on any host; a shared rate-limit store; backups by
   the database service. The domain, the ports, the routes and the templates do not change.

## Settings

| Key | Class | Default | Bounds | Where |
|---|---|---|---|---|
| `RATE_LIMIT_STORAGE_URI` | B (secret, also as `_FILE`) | empty, meaning `memory://` | a scheme the limits library knows | `.env.example`; tied to the host: only the host knows the shared store; its address may carry credentials |
| `LOAD_P95_WARN_MS` | C | 1000 | 100 to 10000 | System status, the p95 write time above which it warns (point 2) |
| `LOAD_RETENTION_DAYS` | C | 30 | 7 to 365 | System status, how long the hourly measurements are kept |

Hard-coded on purpose: the duration buckets of the measurement (a storage format: counts of one
set of edges cannot be added to another), the quantile (95 %) and the period System status sums
(24 hours), both from the triggers' wording, how often a process writes its counts (a minute: only
how fresh System status is) and how often the worker prunes (six hours). A busy timeout warns at
the first one: the trigger of point 2 is "any", not a rate. The percentile is read from the web
process's writes only: the worker's job-queue polls are tens of thousands a day and would bury the
writes people wait for.

When a shared rate-limit store is configured and unreachable, slowapi raises on every limited
endpoint (fail closed); whether to degrade to a process-local count instead is decided with the
ADR of point 5, which also adds the flow (caller addresses in an external store) to
`docs/dataflow.md` and `docs/threat-model.md`.

## Consequences

- The decision of 2026-10-23 stands; this ADR explains its limits and gives reviewers a
  concrete answer to "does it scale?".
- The three seams cost little and are testable now: the contract test for the write lock runs
  against the SQL unit of work and the in-memory fake alike.
- A client with a hard high-availability requirement today cannot be served by this shape; the
  answer is to take the step in point 5 first, not to stretch one VM.
- `docs/runbook.md` gets the triggers and where to read the measurements.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 1 | Stay on one VM with SQLite: policy, in force (ADR 0002, CLAUDE.md) | #1013 | merged |
| 2 | The triggers named, and where to read them: the runbook section *Scaling: when one server is no longer enough* | #1013 | merged |
| 3a | The rate limiter's storage as a setting: `rate_limit_storage_uri` (`app/config.py`, class B), `configure_rate_limits(storage_uri=)` in `app/web/protection.py`; a shared store is never cleared at start. Only `memory://` runs without more: a networked store needs its client package, added with the ADR of point 5 | #1013 | merged |
| 3b | The write lock only through the unit of work, and a contract test that names the guarantee, not SQLite: `tests/adapters/db/test_booking_lock_contract.py` (three concurrent bookings of the last place, on separate connections of the SQL adapter and on the fake) | #1013 | merged |
| 3c | Backup and restore behind one interface: `DatabaseBackup`, `SqliteBackup` and `database_backup(url)` in `app/adapters/db/backup.py`, used by the CLI, the worker and System status | #1013 | merged |
| 4 | Measure: every write transaction records its lock wait, hold time and busy timeout (`locked_session` in `app/adapters/db/uow.py`, `app/domain/db_load.py`), flushed each minute by web and worker (`app/domain/db_load_service.py`) into `db_load_hour` (migration 0124, reversible), shown as *Database load* on System status (`app/admin/load_view.py`) with `load_p95_warn_ms` and `load_retention_days` (class C) | #1013 | merged |

Point 5 has no step here: it is not decided by this ADR. The step beyond one VM (an external
database and more than one `web`, backlog SC-6) is its own ADR, written when a trigger of point 2
holds; the product owner expects that on 2026-12-19.
