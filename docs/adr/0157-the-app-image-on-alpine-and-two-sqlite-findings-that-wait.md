# 0157. The app image on Alpine, and two SQLite findings that wait for a fix

Status: accepted (2026-12-26), requested by the product owner, who decided point 3 in the
conversation of 2026-12-26 ("wait for the fix and record the decision"). Built: steps 0 to 2; step 2
closed both findings of point 3 with SQLite 3.54.1-r2 from Alpine (#PRNUM). Amends ADR 0155 point 6
for the two findings of point 3 only.

## Context

The daily watch (ADR 0155) reported 93 P1 findings in the app image of v0.8.0 (#1256). All sit in
packages of Debian 12, and Debian has a fix for none of them. ADR 0155 gives a P1 seven days and
says that a package without a fix is raised, replaced or removed, never waited for.

The same application was built on other bases on 2026-12-26 and scanned with the watch's own grype
version and ranking:

| Base of the app image | P1 | P3 | Size |
|---|---|---|---|
| `python:3.12-slim-bookworm` (today) | 98 | 324 | 472 MB |
| `python:3.12-slim-trixie` | 67 | 172 | 464 MB |
| `python:3.12-alpine3.25` | 2 | 33 | 363 MB |
| Wolfi with its own Python 3.12 | 2 | 11 | 386 MB |

(98 and not 93, because the vulnerability database was newer than the one of the report.)

The two that remain are the same everywhere: CVE-2026-154739 and CVE-2026-154740, heap overflows
in FTS5, SQLite's full-text search. They affect every SQLite up to and including 3.55.0, the
newest one, so no base image is without them.

## Decision

1. **The app image is built on `python:3.12-alpine3.25`**, both the build and the runtime stage.
   It is the official Python image with a numbered Alpine release, pinned by tag and digest.
   Renovate proposes new digests of that tag, not the next Alpine release, because it keeps the
   suffix `-alpine3.25`: a person raises it within a month after the official image offers the
   next one (runbook). Security updates the tag does not carry yet are pinned in the Dockerfile,
   as in the proxy image.
2. **Not chosen.** Debian 13 keeps 67 findings. Wolfi has no numbered releases and its Python is a
   snapshot build; it is the fallback if Alpine's C library (musl) gives trouble.
3. **CVE-2026-154739 and CVE-2026-154740 wait for SQLite's fix.** This is an exception to ADR 0155
   point 6 for these two findings and no other. The reasons:
   - The application uses no full-text search: no table, no query, no migration. A test keeps it
     that way (`tests/test_no_full_text_search.py`).
   - An attacker must run SQL of their own or have the application open a crafted database file.
     Nobody outside can do either: SQL is written only in `app/adapters/db/` and a database file
     comes only from the operator's own backup.
   - The alternative, building SQLite ourselves without FTS5, puts the care for a database engine
     and its security updates on this project.
4. **The exception hides nothing and ends by itself.** No scanner exclusion is added (ADR 0051):
   the daily watch keeps both findings in its report issue as P1. They are looked at every week.
   The exception ends when one of these happens:
   - a SQLite with the fix is in Alpine: the pin in the Dockerfile is raised, answered as a P1;
   - either CVE becomes P0, or a way to reach it without running SQL becomes known: it is then
     answered as ADR 0155 says, without this exception;
   - it is 2027-03-26 and there is still no fix: the product owner decides again.

## Settings

None. The base image is a property of the build, not of an installation.

**Fixed on purpose:** the two CVE numbers and the date of point 4. Another finding that should wait
needs a decision of its own.

## Build status

| Step | What | PR | State |
|---|---|---|---|
| 0 | ADR proposed, with the exception of point 3 | #1262 | merged |
| 1 | The app image on `python:3.12-alpine3.25`; the test that no full-text search is used | #1262 | merged |
| 2 | The two findings closed: the SQLite with the fix pinned, or the decision of 2027-03-26 | #PRNUM | merged |

## Consequences

- The report issue stays open with these two findings. It does not mean that something was
  forgotten; this ADR is the answer.
- Scanners know less about Alpine than about Debian, so part of the drop may be missing data. The
  smaller number of packages is certain.
- musl replaces glibc. Every compiled dependency in `uv.lock` has a ready-made wheel for it on
  amd64 and arm64; a new dependency without one would have to be compiled in the build.
- There is no `bash` and no `apt` in the container. The scripts of this repository call only
  `python`, `alembic`, `sh` and basic commands that BusyBox has, such as `rm` and `printenv`.
- SQLite goes from 3.40.1 to 3.54.1. The file format stays the same: an empty database made by v0.8.0
  was opened, migrated down and up, and opened again by v0.8.0. No migration is part of this change.
