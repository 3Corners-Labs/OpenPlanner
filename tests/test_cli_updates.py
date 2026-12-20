"""Operator commands of the host updater (ADR 0029, ADR 0048): claim, steps, report, backup
and restore."""

import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.cli import (
    _backup,
    _backup_idp,
    _restore,
    _restore_idp,
    _update_claim,
    _update_progress,
    _update_report,
    main,
)
from app.config import Settings
from app.domain.admin import AdminService
from app.domain.update_service import UpdateService
from app.domain.updates import Release, ReleaseCheck, UpdateStatus, UpdateStep, Version
from tests.fakes.clock import FixedClock
from tests.fakes.cluster_updater import (
    FakeKube,
    FakeRegistry,
    load_updater,
    reference_of,
    updater_for,
)
from tests.support.database import migrated_database
from tests.support.domain import DEMO_SUPERUSER, NOW

RELEASE = Release(Version(1, 4, 0), "https://github.com/acme/openplanner/releases/tag/v1.4.0")


@pytest.fixture
def configured(settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    url = migrated_database(tmp_path, monkeypatch, "updates")
    return settings.model_copy(update={"database_url": url, "app_version": "1.3.0"})


async def requested(settings: Settings) -> int:
    """Store a release check and a superuser's update request; return its id."""
    engine = create_engine(settings.database_url)
    try:
        uow, clock = SqlUnitOfWork(engine), FixedClock(NOW)
        async with uow.locked() as tx:
            await tx.save_release_check(ReleaseCheck(NOW, RELEASE))
        service = UpdateService(
            uow, clock, AdminService(uow, clock), current=Version(1, 3, 0), releases=None
        )
        created = await service.request_update(DEMO_SUPERUSER)
    finally:
        await engine.dispose()
    return created.id or 0


async def test_claim_prints_the_request_once(configured: Settings) -> None:
    request_id = await requested(configured)
    assert await _update_claim(configured) == f"{request_id} update 1.4.0 1.3.0\n"
    assert await _update_claim(configured) == ""


async def test_report_from_the_new_version(configured: Settings) -> None:
    request_id = await requested(configured)
    await _update_claim(configured)
    new = configured.model_copy(update={"app_version": "1.4.0"})
    assert await _update_report(new, request_id, "succeeded", "") == ("succeeded\n", 0)


async def test_report_refuses_nonsense(configured: Settings) -> None:
    request_id = await requested(configured)
    await _update_claim(configured)
    assert (await _update_report(configured, request_id, "running", ""))[1] == 2
    assert (await _update_report(configured, request_id, "failed", "Kapot!"))[1] == 1
    assert (await _update_report(configured, 999, "failed", "updater_error"))[1] == 1
    report = await _update_report(configured, request_id, "rolled_back", "health_check_failed")
    assert report == ("rolled_back\n", 0)
    assert (await _update_report(configured, request_id, "failed", ""))[1] == 1


async def test_progress_records_the_step(configured: Settings) -> None:
    request_id = await requested(configured)
    assert (await _update_progress(configured, request_id, "pulling"))[1] == 1  # not claimed
    await _update_claim(configured)
    assert await _update_progress(configured, request_id, "backing_up") == ("backing_up\n", 0)
    assert (await _update_progress(configured, request_id, "pulling"))[1] == 1  # going back
    assert (await _update_progress(configured, request_id, "waiting"))[1] == 2
    assert (await _update_progress(configured, request_id, "rm -rf"))[1] == 2


def test_backup_restore_and_prune(configured: Settings) -> None:
    assert _backup(configured, "request-1", prune=True).startswith("backup written: request-1")
    assert "restored request-1" in _restore(configured, "request-1")
    assert _backup(configured, None, prune=True) == "old backups deleted: 0\n"


async def test_restored_database_has_the_state_of_the_backup(configured: Settings) -> None:
    _backup(configured, "before", prune=False)
    await requested(configured)
    _restore(configured, "before")
    engine = create_engine(configured.database_url)
    try:
        async with SqlUnitOfWork(engine).read() as tx:
            assert await tx.get_update_requests() == []
    finally:
        await engine.dispose()


def test_main_rejects_an_unknown_step(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["update-progress", "1", "waiting"])
    assert UpdateStep.PULLING.value in capsys.readouterr().err


def test_main_rejects_an_unknown_status(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["update-report", "1", "done"])
    assert UpdateStatus.SUCCEEDED.value in capsys.readouterr().err


def test_version_prints_release_and_commit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # ADR 0052: the operator's check of what runs on the host, without the portal.
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.setenv("APP_VERSION", "0.3.0")
    monkeypatch.setenv("APP_COMMIT", "ce5602a8f4e1b2c3d4e5f60718293a4b5c6d7e8f")
    assert main(["version"]) == 0
    assert capsys.readouterr().out == (
        "version 0.3.0\ncommit ce5602a8f4e1b2c3d4e5f60718293a4b5c6d7e8f\n"
    )


def test_version_of_a_development_build(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ENVIRONMENT", "dev")
    monkeypatch.delenv("APP_VERSION", raising=False)
    monkeypatch.delenv("APP_COMMIT", raising=False)
    assert main(["version"]) == 0
    assert capsys.readouterr().out == "version none (no release)\ncommit unknown\n"


@pytest.mark.parametrize("unhealthy", [False, True])
async def test_the_cluster_updater_reads_the_claim_and_its_reports_are_accepted(
    configured: Settings, unhealthy: bool
) -> None:
    # ADR 0114 point 12: the claim line this CLI writes is the one the cluster updater parses,
    # and every outcome it reports is one this CLI records.
    request_id = await requested(configured)
    updater = load_updater()
    kube = FakeKube(claim=await _update_claim(configured))
    if unhealthy:
        kube.unhealthy.add(reference_of("1.4.0"))
    with updater_for(updater, kube, FakeRegistry()) as cluster_updater:
        assert cluster_updater.once() == 0
    (report,) = kube.reports()
    assert report[0] == str(request_id)
    for step in kube.steps():
        assert (await _update_progress(configured, request_id, step))[1] == 0
    reporter = configured.model_copy(update={"app_version": "1.3.0" if unhealthy else "1.4.0"})
    status, reason = report[1], report[2] if len(report) > 2 else ""
    assert await _update_report(reporter, request_id, status, reason) == (f"{status}\n", 0)


DUMP = b"-- PostgreSQL database dump\nSELECT 1;\n-- PostgreSQL database dump complete\n"


def test_the_provider_dump_is_kept_and_given_back(configured: Settings) -> None:
    # ADR 0106 step 5c: the updater pipes pg_dump in and psql out of these two commands.
    assert _backup_idp(configured, "request-1", DUMP) == "provider dump written: request-1\n"
    assert _restore_idp(configured, "request-1") == DUMP
    assert _backup(configured, None, prune=True) == "old backups deleted: 0\n"


def test_a_cut_off_provider_dump_is_refused(configured: Settings) -> None:
    with pytest.raises(ValueError, match="complete"):
        _backup_idp(configured, "request-1", b"-- PostgreSQL database dump\n")


def test_main_writes_and_reads_the_provider_dump(
    configured: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capfdbinary: pytest.CaptureFixture[bytes],
) -> None:
    monkeypatch.setenv("DATABASE_URL", configured.database_url)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(DUMP)))

    assert main(["backup-idp", "request-2"]) == 0
    capfdbinary.readouterr()
    assert main(["restore-idp", "request-2"]) == 0

    assert capfdbinary.readouterr().out == DUMP


def test_main_refuses_a_missing_provider_dump(
    configured: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", configured.database_url)

    assert main(["restore-idp", "request-3"]) == 1
    assert "no provider dump" in capsys.readouterr().err


def test_main_says_whether_the_dump_could_not_be_written_or_read(
    configured: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", configured.database_url)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(DUMP)))

    def full_disk(*_: object) -> str:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("app.cli._backup_idp", full_disk)
    assert main(["backup-idp", "request-4"]) == 1
    assert "cannot be written (No space left on device)" in capsys.readouterr().err

    monkeypatch.setattr("app.cli._restore_idp", full_disk)
    assert main(["restore-idp", "request-4"]) == 1
    assert "cannot be read (No space left on device)" in capsys.readouterr().err


class _Broken:
    """A standard stream that fails on the side the test names."""

    def read(self) -> bytes:
        raise OSError(5, "Input/output error")

    def write(self, _: bytes) -> int:
        raise OSError(32, "Broken pipe")

    def flush(self) -> None:
        return None


def test_main_names_the_side_of_the_transfer_that_failed(
    configured: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("DATABASE_URL", configured.database_url)
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=_Broken()))
    assert main(["backup-idp", "request-5"]) == 1
    assert "cannot be read (Input/output error)" in capsys.readouterr().err

    monkeypatch.setattr("app.cli._restore_idp", lambda *_: DUMP)
    monkeypatch.setattr("sys.stdout", SimpleNamespace(flush=lambda: None, buffer=_Broken()))
    assert main(["restore-idp", "request-5"]) == 1
    assert "cannot be written (Broken pipe)" in capsys.readouterr().err
