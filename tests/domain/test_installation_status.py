"""How an installation stands, as codes for who runs it (ADR 0159 point 7)."""

import threading
from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from app.domain.backup_age import BACKUP_GRACE, BACKUP_LIFETIME, BackupAge, BackupGrade
from app.domain.data_migrations import DataMigrationProgress, MigrationState
from app.domain.installation_status import (
    InstallationStatus,
    InstallationStatusService,
    Measurements,
    WorkerState,
)
from app.domain.job_plan import QueueCounts
from app.domain.maintenance import OFF, MaintenanceState, MaintenanceStatus
from app.domain.storage import GradedStorage, StorageGrade, StorageUsage
from app.domain.tls import CertificateCheck, Finding
from app.domain.update_service import UpdateOverview
from app.domain.updates import (
    LineStatus,
    ReleaseCheck,
    SupportLine,
    UpdateAction,
    UpdateChannel,
    UpdateRequest,
    UpdateStatus,
    Version,
)
from app.domain.worker_check import WorkerHeartbeat
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.domain import NOW

UPDATES = UpdateOverview(
    enabled=True,
    channel=next(iter(UpdateChannel)),
    auto_apply=False,
    current=Version(1, 2, 0),
    check=ReleaseCheck(NOW, None),
    newest=None,
    available=None,
    open=None,
    unclaimed=False,
    restore=None,
    history=[],
)
WELL = InstallationStatus(
    at=NOW,
    version="1.2.0",
    commit="abc",
    updates=UPDATES,
    worker=WorkerState(WorkerHeartbeat(NOW, "1.2.0"), alive=True),
    queue=QueueCounts(pending=3, running=1),
    certificate=CertificateCheck(NOW, "x.test", Finding.OK),
    backups=BackupAge(1, NOW - timedelta(hours=1)),
    storage=GradedStorage(StorageUsage(50, 100, 10), StorageGrade.OK),
    maintenance=MaintenanceStatus(OFF),
)


def ended(status: UpdateStatus, ago: timedelta) -> UpdateRequest:
    return UpdateRequest(
        1,
        UpdateAction.UPDATE,
        Version(1, 3, 0),
        Version(1, 2, 0),
        "sub-super",
        NOW - ago - timedelta(minutes=5),
        status,
        finished_at=NOW - ago,
    )


def test_a_healthy_installation_needs_no_attention() -> None:
    assert WELL.attention == ()
    assert WELL.backup_grade is BackupGrade.OK


def test_what_was_never_measured_is_no_finding() -> None:
    unknown = replace(WELL, certificate=None, storage=None, backups=None)

    assert unknown.attention == ()
    assert unknown.backup_grade is BackupGrade.NONE


@pytest.mark.parametrize(
    ("changed", "code"),
    [
        (
            replace(WELL, maintenance=MaintenanceStatus(MaintenanceState(True))),
            "maintenance",
        ),
        (replace(WELL, worker=WorkerState(None, alive=False)), "worker_silent"),
        (
            replace(WELL, worker=WorkerState(WorkerHeartbeat(NOW, "1.1.0"), alive=True)),
            "worker_version_differs",
        ),
        (replace(WELL, queue=QueueCounts(failed=1)), "jobs_failed"),
        (replace(WELL, queue=QueueCounts(pending=1, overdue=1)), "jobs_overdue"),
        (
            replace(WELL, certificate=CertificateCheck(NOW, "x.test", Finding.EXPIRING)),
            "certificate_expiring",
        ),
        (
            replace(WELL, storage=GradedStorage(StorageUsage(1, 100, 10), StorageGrade.CRITICAL)),
            "storage_critical",
        ),
        (
            replace(
                WELL,
                backups=BackupAge(2, NOW - BACKUP_LIFETIME - BACKUP_GRACE - timedelta(minutes=1)),
            ),
            "update_backup_overdue",
        ),
        *(
            (replace(WELL, updates=replace(UPDATES, **change)), code)
            for change, code in (
                ({"history": [ended(UpdateStatus.FAILED, timedelta(hours=1))]}, "update_failed"),
                (
                    {"history": [ended(UpdateStatus.ROLLED_BACK, timedelta(hours=1))]},
                    "update_failed",
                ),
                ({"check": ReleaseCheck(NOW, None, "server_error")}, "update_check_failed"),
                ({"unclaimed": True}, "update_unclaimed"),
                ({"support": SupportLine("1.2", LineStatus.ENDED)}, "version_unsupported"),
                (
                    {"data_migrations": [DataMigrationProgress("m", MigrationState.FAILED)]},
                    "data_migration_failed",
                ),
            )
        ),
    ],
)
def test_each_problem_has_its_own_code(changed: InstallationStatus, code: str) -> None:
    assert changed.attention == (code,)


def test_a_silent_worker_is_not_also_reported_as_another_version() -> None:
    silent = replace(WELL, worker=WorkerState(WorkerHeartbeat(NOW, "1.1.0"), alive=False))

    assert silent.attention == ("worker_silent",)


@pytest.mark.parametrize(
    "request_",
    [
        ended(UpdateStatus.SUCCEEDED, timedelta(hours=1)),
        ended(UpdateStatus.FAILED, timedelta(days=3)),
    ],
)
def test_a_success_or_an_old_failure_is_no_finding(request_: UpdateRequest) -> None:
    assert replace(WELL, updates=replace(UPDATES, history=[request_])).attention == ()


async def test_the_disk_is_never_read_on_the_event_loop() -> None:
    """A slow disk must not hold up the other requests of the process."""
    threads: list[int] = []

    def looked() -> None:
        threads.append(threading.get_ident())

    uow = InMemoryUnitOfWork()
    clock = FixedClock(NOW)
    updates = AsyncMock()
    updates.standing.return_value = UPDATES
    maintenance = AsyncMock()
    maintenance.status.return_value = WELL.maintenance
    measured = Measurements(looked, looked, lambda: timedelta(1), lambda: timedelta(1))
    service = InstallationStatusService(
        uow, clock, lambda: updates, maintenance, measured, version="1.2.0", commit="abc"
    )

    await service.current()

    assert len(threads) == 2
    assert threading.get_ident() not in threads
