"""How an installation stands, for who runs it (ADR 0159 point 7).

One picture of what the portal spreads over *System status*, *Updates* and *Maintenance*, read by
the operations client through ``GET /installation``. The service checks nothing itself: it reads
what the worker, the updater and the certificate check stored, and measures the data volume.

    InstallationStatusService.current ─► InstallationStatus ─► attention: codes, empty when well

Everything here is a count, a code, a version or a time. Nothing names an organisation, a team, a
person, a host or a file; keep it that way when adding a field.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.domain.backup_age import BackupAge, BackupGrade, backup_grade
from app.domain.data_migrations import MigrationState
from app.domain.job_plan import QueueCounts
from app.domain.maintenance import MaintenanceStatus
from app.domain.maintenance_service import MaintenanceService
from app.domain.ports import Clock, UnitOfWork
from app.domain.storage import GradedStorage, StorageGrade
from app.domain.tls import CertificateCheck
from app.domain.update_service import UpdateOverview, UpdateService
from app.domain.updates import LineStatus, UpdateRequest, UpdateStatus, recent_outcome
from app.domain.worker_check import WorkerHeartbeat, is_fresh


@dataclass(frozen=True)
class WorkerState:
    """The worker's last heartbeat and whether it is recent enough to count as running."""

    heartbeat: WorkerHeartbeat | None
    alive: bool


@dataclass(frozen=True)
class InstallationStatus:
    """The picture at one moment.

    Attributes:
        at: When it was taken (UTC).
        version: ``APP_VERSION`` of the web process; empty for a build that is no release.
        commit: The commit the image was built from; empty for a local build.
        updates: What the updates page knows.
        worker: The worker's heartbeat.
        queue: The job queue of the whole installation.
        certificate: The latest check of the public address; ``None`` before the first.
        backups: The update back-ups on the data volume; ``None`` when there are none or this
            kind of database has no back-up by the application.
        storage: The data volume; ``None`` when it cannot be measured.
        maintenance: Whether maintenance is on.
    """

    at: datetime
    version: str
    commit: str
    updates: UpdateOverview
    worker: WorkerState
    queue: QueueCounts
    certificate: CertificateCheck | None
    backups: BackupAge | None
    storage: GradedStorage | None
    maintenance: MaintenanceStatus

    @property
    def backup_grade(self) -> BackupGrade:
        """How the oldest update back-up stands against its lifetime."""
        return backup_grade(self.backups, self.at)

    @property
    def latest_outcome(self) -> UpdateRequest | None:
        """The update that ended in the last day, as the portal's banner shows it."""
        return recent_outcome(self.updates.history, self.at)

    @property
    def attention(self) -> tuple[str, ...]:
        """The codes of what a person should look at, in a fixed order; empty when well."""
        certificate, storage = self.certificate, self.storage
        ended = self.latest_outcome
        support = self.updates.support
        migrations = self.updates.data_migrations
        beat = self.worker.heartbeat
        findings = (
            ("maintenance", self.maintenance.active),
            ("worker_silent", not self.worker.alive),
            (
                "worker_version_differs",
                self.worker.alive and beat is not None and beat.differs_from(self.version),
            ),
            ("jobs_failed", self.queue.failed > 0),
            ("jobs_overdue", self.queue.overdue > 0),
            (
                f"certificate_{certificate.finding.value}" if certificate else "",
                certificate is not None and not certificate.ok,
            ),
            (
                f"storage_{storage.grade.value}" if storage else "",
                storage is not None and storage.grade is not StorageGrade.OK,
            ),
            (
                "update_failed",
                ended is not None
                and ended.status in (UpdateStatus.FAILED, UpdateStatus.ROLLED_BACK),
            ),
            ("update_check_failed", bool(self.updates.check and self.updates.check.error)),
            ("update_unclaimed", self.updates.unclaimed),
            ("version_unsupported", support is not None and support.status is LineStatus.ENDED),
            ("data_migration_failed", any(m.state is MigrationState.FAILED for m in migrations)),
            ("update_backup_overdue", self.backup_grade is BackupGrade.OVERDUE),
        )
        return tuple(code for code, found in findings if found)


@dataclass(frozen=True)
class Measurements:
    """What the service reads outside the database, each time it is asked.

    ``storage`` and ``backups`` read the disk and are called in a thread of their own.

    Attributes:
        storage: Measures and grades the data volume; ``None`` when it cannot be measured.
        backups: Looks at the update back-ups.
        overdue_after: How long past its time a pending job is overdue (``job_overdue_minutes``).
        heartbeat_max_age: How old a heartbeat may be (``worker_heartbeat_max_age_seconds``).
    """

    storage: Callable[[], GradedStorage | None]
    backups: Callable[[], BackupAge | None]
    overdue_after: Callable[[], timedelta]
    heartbeat_max_age: Callable[[], timedelta]


class InstallationStatusService:
    """Takes the picture. It authorises nothing: its route needs ``installation:status``.

    Args:
        uow: Opens read transactions.
        clock: Current time.
        updates: Returns the update service, which is rebuilt when settings change.
        maintenance: Tells whether maintenance is on.
        measurements: What is read outside the database.
        version: The running version (``APP_VERSION``).
        commit: The commit of the image (``APP_COMMIT``).
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        updates: Callable[[], UpdateService],
        maintenance: MaintenanceService,
        measurements: Measurements,
        *,
        version: str,
        commit: str,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._clock = clock
        self._updates = updates
        self._maintenance = maintenance
        self._measurements = measurements
        self._version = version
        self._commit = commit

    async def current(self) -> InstallationStatus:
        """Return how the installation stands now."""
        now = self._clock.now()
        measured = self._measurements
        updates = await self._updates().standing()
        maintenance = await self._maintenance.status()
        async with self._uow.read() as tx:
            heartbeat = await tx.get_worker_heartbeat()
            queue = await tx.count_jobs(now - measured.overdue_after())
            certificate = await tx.get_certificate_check()
        # Both look at the disk, which may be slow: never on the event loop.
        backups, storage = await asyncio.gather(
            asyncio.to_thread(measured.backups), asyncio.to_thread(measured.storage)
        )
        alive = heartbeat is not None and is_fresh(
            heartbeat.seen_at, now, measured.heartbeat_max_age()
        )
        return InstallationStatus(
            at=now,
            version=self._version,
            commit=self._commit,
            updates=updates,
            worker=WorkerState(heartbeat, alive),
            queue=queue,
            certificate=certificate,
            backups=backups,
            storage=storage,
            maintenance=maintenance,
        )
