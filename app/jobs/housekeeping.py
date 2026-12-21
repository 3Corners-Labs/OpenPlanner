"""Worker housekeeping: watch the data volume and give freed database pages back (ADR 0040).

Called once per worker loop, after the due jobs:

    measure ─► grade ─► not ok? ─► log storage.degraded (on change, then hourly)
                     ─► changed? ─► system event storage.check (superuser's audit log)
    critical ─► brake: every diagnostic mode ends, so no debug events are written (part 4)
    hourly ─► PRAGMA incremental_vacuum ─► pages back to the file system
    daily ─► erase the archived groups nothing refers to any more (ADR 0084 step 3)
    hourly ─► delete ended and expired admin sessions (ADR 0098 step 2)
    daily ─► erase staff records without a login for ``staff_retention_days`` (ADR 0046 step 2)
    hourly ─► delete update back-ups older than a day, the second safety net (ADR 0102 point 10)
    daily ─► merge booking rows past booking_row_retention_days into daily counts and delete
             them (ADR 0102 step 4)
    every minute ─► the watchdog round of requests: lease expiry, cancellation, expiry,
             recovery, deletion of request-level records (ADR 0121 step 5)
    every five minutes ─► bring purges forward to the organisation's shorter period (ADR 0149)
    daily ─► retention sweep: purge personal data the purge job missed, alert on a backlog
             ─► purged something? ─► PRAGMA wal_checkpoint(TRUNCATE) (WP-A3)
    hourly ─► remove the previous webhook secrets whose overlap has ended (ADR 0124 point 8)

The stdout log does not depend on the database: when the disk is full, writing the system
event may fail, and monitoring must still see the problem. Housekeeping never stops the loop;
every failure is logged with its type only.
"""

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from functools import partial

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.backup import DatabaseBackup, database_backup
from app.adapters.db.maintenance import checkpoint_wal, measure_storage, reclaim_free_pages
from app.domain.alerts import open_conditions
from app.domain.booking_rollup import RollupResult
from app.domain.db_load_service import FLUSH_EVERY, PRUNE_EVERY, LoadService
from app.domain.deletion_round import RoundResult
from app.domain.ports import Clock, UnitOfWork
from app.domain.request_watch import WatchResult
from app.domain.retention_sweep import SweepResult
from app.domain.scheduling import MIN_RESCHEDULE_AUTO_DELAY_MINUTES
from app.domain.storage import (
    MIB,
    STORAGE_EVENT,
    StorageGrade,
    StorageLimits,
    StorageUsage,
    StorageWatch,
    assess,
)
from app.domain.system_log import SystemLog
from app.domain.tunable import value_of

log = structlog.get_logger()

REMIND_EVERY = timedelta(hours=1)
"""How often a grade that is not ok is logged again."""

RECLAIM_EVERY = timedelta(hours=1)
"""How often freed database pages are returned to the file system."""

SWEEP_EVERY = timedelta(days=1)
"""How often the retention sweep runs (fixed privacy rule, CLAUDE.md: nightly)."""

ERASE_EVERY = timedelta(days=1)
"""How often archived groups are swept (ADR 0084 step 3); the delay itself is a setting."""


ROLLUP_EVERY = timedelta(days=1)
"""How often old booking rows are merged into daily counts; the term itself is a setting."""

SESSIONS_EVERY = timedelta(hours=1)
"""How often ended and expired admin sessions are deleted; the lifetime is a setting."""

REQUESTS_EVERY = timedelta(hours=1)
"""How often the bots' expired change requests are deleted; the retention is a setting."""

AUTO_EVERY = timedelta(minutes=MIN_RESCHEDULE_AUTO_DELAY_MINUTES)
"""How often the automatic proposals of the rebooking assistant look at the short slots
(ADR 0057 point 6): as often as the shortest delay a group may set, so a due shortfall waits
at most this long past its delay."""

WATCH_EVERY = timedelta(minutes=1)
"""How often the watchdog round of requests runs (ADR 0121 step 5): a lease of one minute ends
at most a minute late; a fixed cadence, like ``AUTO_EVERY``, not a setting."""

STAFF_EVERY = timedelta(days=1)
"""How often staff records past their retention are erased; the period is a setting."""


SECRETS_EVERY = timedelta(hours=1)
"""How often the previous webhook secrets whose overlap ended are removed (ADR 0124 point 8): the
rule is the clock at each delivery, so this only tidies, and an hour is plenty."""

SUFFIXES_EVERY = timedelta(hours=1)
"""How often replaced platform suffixes that no account carries are forgotten (ADR 0106 point 10):
a fixed timer of the worker, not a setting; the answer comes from the provider's directory."""

DELETION_EVERY = timedelta(minutes=5)
"""How often purges that are due under an organisation's shorter period are brought forward
(ADR 0149)."""

BACKUPS_EVERY = timedelta(hours=1)
"""How often update back-ups past their lifetime are deleted (the lifetime is fixed, ADR 0102)."""


class Housekeeping:
    """Storage watch and page reclaim for the worker loop.

    Args:
        engine: The database engine.
        uow: Writes the system events.
        clock: Current time.
        limits: Storage grade boundaries.
        measure: Returns the current usage, or ``None`` when unknown (tests pass a fake).
        brake: Ends diagnostic mode, with the reason; called every loop at grade critical.
        erase: Erases the archived groups that qualify and returns the count; called once per
            ``ERASE_EVERY``.
        sweep: Runs the retention sweep and returns what it found; called once per
            ``SWEEP_EVERY``.
        clean_sessions: Deletes the ended and expired admin sessions and returns the count;
            called once per ``SESSIONS_EVERY``.
        suspend_staff: Suspends the people who stayed away longer than their organisation allows
            and returns the count (ADR 0046 point 9b); called once per ``STAFF_EVERY``, before
            the erasing.
        erase_staff: Erases the staff records past ``staff_retention_days`` and returns the
            count; called once per ``STAFF_EVERY``.
        prune_requests: Deletes the bots' change requests past
            ``agent_change_request_retention_days`` and returns the count (ADR 0023 step 2b);
            called once per ``REQUESTS_EVERY``.
        auto_proposals: Sends the rebooking assistant's proposals for the groups that let it and
            returns how many went (ADR 0057 point 6); called once per ``AUTO_EVERY``.
        backups: The database's update back-ups (ADR 0036), or ``None`` to leave them to the
            updater; pruned once per ``BACKUPS_EVERY``.
        rollup: Merges old booking rows into daily counts and deletes them (ADR 0102 step 4);
            called once per ``ROLLUP_EVERY``.
        watch_requests: The watchdog round of requests (ADR 0121 step 5); called once per
            ``WATCH_EVERY``.
        drop_secrets: Removes the previous webhook secrets whose overlap has ended and returns the
            count (ADR 0124 point 8); called once per ``SECRETS_EVERY``.
        release_suffixes: Lets go of the replaced platform suffixes that no account carries any
            more and returns the count (ADR 0106 point 10); called once per ``SUFFIXES_EVERY``.
        advance_purges: Brings the purges forward that are due under an organisation's shorter
            period (ADR 0149); called once per ``DELETION_EVERY``.
    """

    def __init__(
        self,
        engine: AsyncEngine,
        uow: UnitOfWork,
        clock: Clock,
        limits: StorageLimits | Callable[[], StorageLimits],
        measure: Callable[[], StorageUsage | None],
        brake: Callable[[str], Awaitable[int]] | None = None,
        erase: Callable[[], Awaitable[int]] | None = None,
        sweep: Callable[[], Awaitable[SweepResult]] | None = None,
        clean_sessions: Callable[[], Awaitable[int]] | None = None,
        erase_staff: Callable[[], Awaitable[int]] | None = None,
        backups: DatabaseBackup | None = None,
        rollup: Callable[[], Awaitable[RollupResult]] | None = None,
        prune_requests: Callable[[], Awaitable[int]] | None = None,
        auto_proposals: Callable[[], Awaitable[int]] | None = None,
        watch_requests: Callable[[], Awaitable[WatchResult]] | None = None,
        drop_secrets: Callable[[], Awaitable[int]] | None = None,
        release_suffixes: Callable[[], Awaitable[int]] | None = None,
        suspend_staff: Callable[[], Awaitable[int]] | None = None,
        load: LoadService | None = None,
        advance_purges: Callable[[], Awaitable[RoundResult]] | None = None,
    ) -> None:
        """Store the collaborators; nothing has been logged, reclaimed or erased yet."""
        self._advance_purges = advance_purges
        self._purges_advanced_at: datetime | None = None
        self._release_suffixes = release_suffixes
        self._suffixes_released_at: datetime | None = None
        self._load = load
        self._load_flushed_at: datetime | None = None
        self._load_pruned_at: datetime | None = None
        self._drop_secrets = drop_secrets
        self._secrets_dropped_at: datetime | None = None
        self._watch_requests = watch_requests
        self._requests_watched_at: datetime | None = None
        self._auto_proposals = auto_proposals
        self._auto_proposed_at: datetime | None = None
        self._prune_requests = prune_requests
        self._requests_pruned_at: datetime | None = None
        self._rollup = rollup
        self._rolled_up_at: datetime | None = None
        self._suspend_staff = suspend_staff
        self._staff_suspended_at: datetime | None = None
        self._erase_staff = erase_staff
        self._staff_erased_at: datetime | None = None
        self._clean_sessions = clean_sessions
        self._backups = backups
        self._backups_pruned_at: datetime | None = None
        self._sessions_cleaned_at: datetime | None = None
        self._sweep = sweep
        self._swept_at: datetime | None = None
        self._brake = brake
        self._erase = erase
        self._erased_at: datetime | None = None
        self._engine = engine
        self._clock = clock
        self._limits = limits
        self._measure = measure
        self._watch = StorageWatch(SystemLog(uow, clock), limits, partial(_open_storage, uow))
        self._logged: tuple[str, datetime] | None = None
        self._reclaimed_at: datetime | None = None

    @classmethod
    def for_database(
        cls,
        engine: AsyncEngine,
        uow: UnitOfWork,
        clock: Clock,
        limits: StorageLimits | Callable[[], StorageLimits],
        database_url: str,
        brake: Callable[[str], Awaitable[int]] | None = None,
        erase: Callable[[], Awaitable[int]] | None = None,
        sweep: Callable[[], Awaitable[SweepResult]] | None = None,
        clean_sessions: Callable[[], Awaitable[int]] | None = None,
        erase_staff: Callable[[], Awaitable[int]] | None = None,
        rollup: Callable[[], Awaitable[RollupResult]] | None = None,
        prune_requests: Callable[[], Awaitable[int]] | None = None,
        auto_proposals: Callable[[], Awaitable[int]] | None = None,
        watch_requests: Callable[[], Awaitable[WatchResult]] | None = None,
        drop_secrets: Callable[[], Awaitable[int]] | None = None,
        release_suffixes: Callable[[], Awaitable[int]] | None = None,
        suspend_staff: Callable[[], Awaitable[int]] | None = None,
        load: LoadService | None = None,
        advance_purges: Callable[[], Awaitable[RoundResult]] | None = None,
    ) -> "Housekeeping":
        """Return housekeeping that measures the SQLite file of ``database_url``."""
        return cls(
            engine,
            uow,
            clock,
            limits,
            lambda: measure_storage(database_url),
            brake,
            erase,
            sweep,
            clean_sessions,
            erase_staff,
            _backups_of(database_url),
            rollup,
            prune_requests,
            auto_proposals,
            watch_requests,
            drop_secrets,
            release_suffixes,
            suspend_staff,
            load,
            advance_purges,
        )

    async def run(self) -> None:
        """Watch the storage, then reclaim pages and erase archived groups when due."""
        now = self._clock.now()
        await self._watch_storage(now)
        await self._reclaim(now)
        await self._erase_groups(now)
        await self._bring_purges_forward(now)
        await self._sweep_retention(now)
        await self._clean_admin_sessions(now)
        await self._suspend_staff_records(now)
        await self._erase_staff_records(now)
        await self._prune_change_requests(now)
        await self._send_auto_proposals(now)
        await self._watch_open_requests(now)
        await self._drop_previous_secrets(now)
        await self._release_login_suffixes(now)
        self._prune_backups(now)
        await self._roll_up_bookings(now)
        await self._record_load(now)

    async def _record_load(self, now: datetime) -> None:
        """Write the worker's write-lock measurements and prune old hours (ADR 0036 point 4)."""
        if self._load is None:
            return
        if self._load_flushed_at is None or now - self._load_flushed_at >= FLUSH_EVERY:
            self._load_flushed_at = now
            try:
                await self._load.flush()
            except Exception as exc:  # never stop the loop over housekeeping
                log.warning("db_load.flush_failed", error=type(exc).__name__)
        if self._load_pruned_at is None or now - self._load_pruned_at >= PRUNE_EVERY:
            self._load_pruned_at = now
            try:
                await self._load.prune()
            except Exception as exc:  # never stop the loop over housekeeping
                log.warning("db_load.prune_failed", error=type(exc).__name__)

    async def _drop_previous_secrets(self, now: datetime) -> None:
        """Remove previous webhook secrets past their overlap, once per ``SECRETS_EVERY``."""
        if self._drop_secrets is None:
            return
        if self._secrets_dropped_at is not None and now - self._secrets_dropped_at < SECRETS_EVERY:
            return
        self._secrets_dropped_at = now
        try:
            removed = await self._drop_secrets()
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("webhook.previous_secrets_failed", error=type(exc).__name__)
        else:
            if removed:
                log.info("webhook.previous_secrets_removed", connections=removed)

    async def _release_login_suffixes(self, now: datetime) -> None:
        """Let go of replaced platform suffixes nobody carries, once per ``SUFFIXES_EVERY``."""
        if self._release_suffixes is None:
            return
        due = self._suffixes_released_at
        if due is not None and now - due < SUFFIXES_EVERY:
            return
        self._suffixes_released_at = now
        try:
            released = await self._release_suffixes()
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("login.suffixes_release_failed", error=type(exc).__name__)
        else:
            if released:
                log.info("login.suffixes_released", count=released)

    def _prune_backups(self, now: datetime) -> None:
        """Delete update back-ups past their lifetime, at most once per ``BACKUPS_EVERY``."""
        if self._backups is None:
            return
        if self._backups_pruned_at is not None and now - self._backups_pruned_at < BACKUPS_EVERY:
            return
        self._backups_pruned_at = now
        try:
            deleted = self._backups.prune(now)
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("backups.prune_failed", error=type(exc).__name__)
        else:
            if deleted:
                log.info("backups.pruned", backups=deleted)

    async def _suspend_staff_records(self, now: datetime) -> None:
        """Suspend staff who stayed away too long, at most once per ``STAFF_EVERY``."""
        if self._suspend_staff is None:
            return
        if self._staff_suspended_at is not None and now - self._staff_suspended_at < STAFF_EVERY:
            return
        self._staff_suspended_at = now
        try:
            suspended = await self._suspend_staff()
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("staff.suspend_failed", error=type(exc).__name__)
        else:
            if suspended:
                log.info("staff.suspended_inactive", staff=suspended)

    async def _erase_staff_records(self, now: datetime) -> None:
        """Erase staff records past their retention, at most once per ``STAFF_EVERY``."""
        if self._erase_staff is None:
            return
        if self._staff_erased_at is not None and now - self._staff_erased_at < STAFF_EVERY:
            return
        self._staff_erased_at = now
        try:
            erased = await self._erase_staff()
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("staff.erase_failed", error=type(exc).__name__)
        else:
            if erased:
                log.info("staff.erased", staff=erased)

    async def _prune_change_requests(self, now: datetime) -> None:
        """Delete expired change requests past their retention, once per ``REQUESTS_EVERY``."""
        if self._prune_requests is None:
            return
        due = self._requests_pruned_at is None or now - self._requests_pruned_at >= REQUESTS_EVERY
        if not due:
            return
        self._requests_pruned_at = now
        try:
            deleted = await self._prune_requests()
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("change_requests.prune_failed", error=type(exc).__name__)
        else:
            if deleted:
                log.info("change_requests.pruned", requests=deleted)

    async def _send_auto_proposals(self, now: datetime) -> None:
        """Let the rebooking assistant propose by itself, once per ``AUTO_EVERY`` (ADR 0057)."""
        if self._auto_proposals is None:
            return
        due = self._auto_proposed_at is None or now - self._auto_proposed_at >= AUTO_EVERY
        if not due:
            return
        self._auto_proposed_at = now
        try:
            sent = await self._auto_proposals()
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("reschedule.auto_failed", error=type(exc).__name__)
        else:
            if sent:
                log.info("reschedule.auto_sent", bookings=sent)

    async def _watch_open_requests(self, now: datetime) -> None:
        """Run the watchdog round of requests, at most once per ``WATCH_EVERY``."""
        if self._watch_requests is None:
            return
        due = self._requests_watched_at is None or now - self._requests_watched_at >= WATCH_EVERY
        if not due:
            return
        self._requests_watched_at = now
        try:
            result = await self._watch_requests()
        except Exception as exc:  # never stop the loop; the next round tries again
            log.warning("requests.watch_failed", error=type(exc).__name__)
            return
        if (
            result.changed
            or result.expired_unclaimed
            or result.deleted
            or result.failed
            or result.tasks_ended
        ):
            log.info(
                "requests.watched",
                changed=result.changed,
                expired_unclaimed=result.expired_unclaimed,
                deleted=result.deleted,
                failed=result.failed,
                tasks_ended=result.tasks_ended,
                errors=",".join(result.errors),
            )

    async def _roll_up_bookings(self, now: datetime) -> None:
        """Merge old purged booking rows into daily counts, at most once per ``ROLLUP_EVERY``."""
        if self._rollup is None:
            return
        if self._rolled_up_at is not None and now - self._rolled_up_at < ROLLUP_EVERY:
            return
        self._rolled_up_at = now
        try:
            result = await self._rollup()
        except Exception as exc:  # never stop the loop over housekeeping
            log.error("booking_rows.rollup_failed", error=type(exc).__name__)
        else:
            if result.rows or result.skipped:
                log.info(
                    "booking_rows.rollup",
                    rows=result.rows,
                    days=result.day_counts,
                    skipped=result.skipped,
                )

    async def _clean_admin_sessions(self, now: datetime) -> None:
        """Delete ended and expired admin sessions, at most once per ``SESSIONS_EVERY``."""
        if self._clean_sessions is None:
            return
        if (
            self._sessions_cleaned_at is not None
            and now - self._sessions_cleaned_at < SESSIONS_EVERY
        ):
            return
        self._sessions_cleaned_at = now
        try:
            deleted = await self._clean_sessions()
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("sessions.clean_failed", error=type(exc).__name__)
        else:
            if deleted:
                log.info("sessions.cleaned", sessions=deleted)

    async def _bring_purges_forward(self, now: datetime) -> None:
        """Apply the organisations' shorter periods, at most once per ``DELETION_EVERY``."""
        if self._advance_purges is None:
            return
        due = self._purges_advanced_at is None or now - self._purges_advanced_at >= DELETION_EVERY
        if not due:
            return
        self._purges_advanced_at = now
        try:
            result = await self._advance_purges()
        except Exception as exc:  # never stop the loop; the planned purge and the sweep remain
            log.warning("retention.round_failed", error=type(exc).__name__)
            return
        if result.errors:
            log.warning("retention.round_failed", error=", ".join(sorted(set(result.errors))))
        if result.moved:
            log.info("retention.brought_forward", bookings=result.moved)

    async def _sweep_retention(self, now: datetime) -> None:
        """Purge overdue personal data, at most once per ``SWEEP_EVERY``; alert on a backlog."""
        if self._sweep is None:
            return
        if self._swept_at is not None and now - self._swept_at < SWEEP_EVERY:
            return
        self._swept_at = now
        try:
            result = await self._sweep()
        except Exception as exc:  # never stop the loop over housekeeping
            log.error("retention.sweep_failed", error=type(exc).__name__)
            return
        if result.purged:
            await self._checkpoint()
        if result.notices:
            log.warning("retention.closure_notice", closures=result.notices)
        if result.overdue:
            log.warning(
                "retention.sweep",
                overdue=result.overdue,
                purged=result.purged,
                failed=result.failed,
            )
        if result.backlog or result.failed:
            log.error("retention.backlog", bookings=result.backlog, failed=result.failed)
        if result.held_twice:
            # ADR 0123 point 8: a contact moment offered twice. A count, never a booking.
            log.error("contact_center.held_twice", bookings=result.held_twice)

    async def _checkpoint(self) -> None:
        """Empty the WAL after a sweep that purged, so no older copy of the data stays (WP-A3)."""
        try:
            await checkpoint_wal(self._engine)
        except Exception as exc:  # the purge itself succeeded; the next checkpoint finishes it
            log.warning("retention.checkpoint_failed", error=type(exc).__name__)

    async def _erase_groups(self, now: datetime) -> None:
        """Erase the archived groups that qualify, at most once per ``ERASE_EVERY``."""
        if self._erase is None:
            return
        if self._erased_at is not None and now - self._erased_at < ERASE_EVERY:
            return
        self._erased_at = now
        try:
            erased = await self._erase()
        except Exception as exc:  # never stop the loop over housekeeping
            log.warning("group.erase_failed", error=type(exc).__name__)
        else:
            if erased:
                log.info("group.erase_done", groups=erased)

    async def _watch_storage(self, now: datetime) -> None:
        """Log a degraded grade and record a change; failures are only logged."""
        usage = self._measure()
        if usage is None:
            return
        grade, reason = assess(usage, value_of(self._limits))
        self._log(now, usage, grade, reason)
        if grade is StorageGrade.CRITICAL and self._brake is not None:
            try:
                ended = await self._brake(reason)
            except Exception as exc:  # the disk may be too full even for this
                log.warning("diagnostics.brake_failed", error=type(exc).__name__)
            else:
                if ended:
                    log.warning("diagnostics.braked", modes=ended)
        try:
            await self._watch.observe(usage)
        except Exception as exc:  # e.g. the disk is too full to write the event
            log.warning("storage.record_failed", error=type(exc).__name__)

    def _log(self, now: datetime, usage: StorageUsage, grade: StorageGrade, reason: str) -> None:
        """Log a grade that is not ok on change and then hourly; log the recovery once."""
        if grade is StorageGrade.OK:
            if self._logged is not None:
                log.info("storage.recovered")
                self._logged = None
            return
        if self._logged is not None:
            logged_reason, logged_at = self._logged
            if logged_reason == reason and now - logged_at < REMIND_EVERY:
                return
        level = logging.ERROR if grade is StorageGrade.CRITICAL else logging.WARNING
        log.log(
            level,
            "storage.degraded",
            grade=grade.value,
            reason=reason,
            free_percent=int(usage.free_percent),
            database_mb=usage.database_bytes // MIB,
        )
        self._logged = (reason, now)

    async def _reclaim(self, now: datetime) -> None:
        """Return freed pages to the file system, at most once per ``RECLAIM_EVERY``."""
        if self._reclaimed_at is not None and now - self._reclaimed_at < RECLAIM_EVERY:
            return
        self._reclaimed_at = now
        try:
            pages = await reclaim_free_pages(self._engine)
        except Exception as exc:  # housekeeping; jobs come first
            log.warning("database.reclaim_failed", error=type(exc).__name__)
            return
        if pages:
            log.info("database.reclaimed", pages=pages)


async def _open_storage(uow: UnitOfWork) -> str:
    """Return the reason of the open storage alert, so a restarted watch continues from it."""
    found = await open_conditions(uow, STORAGE_EVENT)
    return found[0].reason if found else ""


def _backups_of(database_url: str) -> DatabaseBackup | None:
    """Return the update back-ups of the database, or ``None`` for one without an implementation."""
    try:
        return database_backup(database_url)
    except ValueError:
        return None
