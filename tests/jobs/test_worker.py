import asyncio
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from app.adapters.db.engine import create_engine
from app.adapters.db.seed import seed_demo
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.integrations import Integrations
from app.config import Settings
from app.domain.alerts import BOOKING_WAVE_EVENT
from app.domain.audit import Outcome
from app.domain.authorization import Scope
from app.domain.checks import CheckArea, CheckStatus, Finding
from app.domain.job_plan import JobType
from app.domain.maintenance import MaintenanceState
from app.domain.scheduling import Organisation, ScheduleRule
from app.domain.services import BookingService
from app.domain.updates import Version
from app.jobs.healthcheck import heartbeat_is_fresh
from app.jobs.worker import run_worker
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeChecker
from tests.support.database import migrated_database
from tests.support.domain import (
    ADA,
    NOW,
    TEST_TOKEN_KEY,
    book_confirmed,
    book_pending,
    make_group,
    participant,
    window,
)

DEADLINE = 15.0
"""Seconds a worker may take for its first round; generous, since tests run in parallel."""


async def _until(condition: Callable[[], bool]) -> None:
    """Wait until ``condition`` holds, failing after ``DEADLINE`` seconds."""
    async with asyncio.timeout(DEADLINE):
        while not condition():  # noqa: ASYNC110 - polls a file the worker writes
            await asyncio.sleep(0.01)


async def test_worker_writes_heartbeat_and_stops_on_event(settings: Settings) -> None:
    stop = asyncio.Event()
    clock = FixedClock()
    task = asyncio.create_task(run_worker(settings, stop, clock=clock))

    await _until(settings.worker_heartbeat_path.exists)
    stop.set()
    await asyncio.wait_for(task, timeout=DEADLINE)

    assert settings.worker_heartbeat_path.read_text() == clock.now().isoformat()


async def test_worker_skips_heartbeat_when_database_is_down(
    unreachable_db_settings: Settings,
) -> None:
    broken = unreachable_db_settings
    stop = asyncio.Event()
    task = asyncio.create_task(run_worker(broken, stop, clock=FixedClock()))

    await asyncio.sleep(0.1)
    stop.set()
    await asyncio.wait_for(task, timeout=DEADLINE)

    assert not broken.worker_heartbeat_path.exists()


def test_heartbeat_fresh_within_max_age(tmp_path: Path) -> None:
    clock = FixedClock()
    path = tmp_path / "hb"
    path.write_text(clock.now().isoformat())
    clock.advance(timedelta(seconds=59))

    assert heartbeat_is_fresh(path, max_age=timedelta(seconds=60), now=clock.now())


def test_heartbeat_stale_after_max_age(tmp_path: Path) -> None:
    clock = FixedClock()
    path = tmp_path / "hb"
    path.write_text(clock.now().isoformat())
    clock.advance(timedelta(seconds=61))

    assert not heartbeat_is_fresh(path, max_age=timedelta(seconds=60), now=clock.now())


@pytest.mark.parametrize("content", [None, "not a timestamp", "2026-01-05T09:00:00"])
def test_heartbeat_missing_or_invalid_is_not_fresh(tmp_path: Path, content: str | None) -> None:
    path = tmp_path / "hb"
    if content is not None:
        path.write_text(content)

    assert not heartbeat_is_fresh(path, max_age=timedelta(seconds=60), now=FixedClock().now())


@pytest.fixture
def migrated_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    return migrated_database(tmp_path, monkeypatch, "releases")


async def test_worker_lists_the_releases_once_per_hour(
    settings: Settings, migrated_url: str
) -> None:
    url = migrated_url
    configured = settings.model_copy(
        update={"database_url": url, "update_repository": "acme/openplanner"}
    )
    calls: list[str] = []

    def github(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        page = "https://github.com/acme/openplanner/releases/tag/v1.4.0"
        # ADR 0067: the worker lists the releases; the channel is applied by the domain.
        return httpx.Response(200, json=[{"tag_name": "v1.4.0", "html_url": page, "body": ""}])

    stop = asyncio.Event()
    task = asyncio.create_task(
        run_worker(configured, stop, clock=FixedClock(), transport=httpx.MockTransport(github))
    )
    await _until(configured.worker_heartbeat_path.exists)
    await asyncio.sleep(0.05)  # a few more iterations: the clock stands still, so no new check
    stop.set()
    await asyncio.wait_for(task, timeout=DEADLINE)

    # The public address round trip (ADR 0086) goes through the same transport.
    # ADR 0116: one check lists the releases and reads the support index, once.
    assert [c for c in calls if c != "/api/v1/instance"] == [
        "/repos/acme/openplanner/releases",
        "/repos/acme/openplanner/contents/support.json",
    ]
    engine = create_engine(url)
    try:
        async with SqlUnitOfWork(engine).read() as tx:
            check = await tx.get_release_check()
    finally:
        await engine.dispose()
    assert check is not None
    assert check.latest is not None
    assert check.latest.version == Version(1, 4, 0)


async def test_worker_reports_maintenance_that_has_been_on_too_long(
    settings: Settings, migrated_url: str
) -> None:
    # ADR 0038 §6: no automatic end; the worker records a system event after the threshold.
    url = migrated_url
    configured = settings.model_copy(update={"database_url": url})
    clock = FixedClock()
    engine = create_engine(url)
    try:
        async with SqlUnitOfWork(engine).locked() as tx:
            await tx.save_maintenance_state(
                MaintenanceState(True, clock.now() - timedelta(hours=5), "host-cli")
            )
    finally:
        await engine.dispose()

    stop = asyncio.Event()
    task = asyncio.create_task(run_worker(configured, stop, clock=clock))
    for _ in range(200):
        if configured.worker_heartbeat_path.exists():
            break
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)  # more iterations: reported once, not on every loop
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    engine = create_engine(url)
    try:
        async with SqlUnitOfWork(engine).read() as tx:
            events = await tx.list_audit_events(Scope(everything=True), 50)
    finally:
        await engine.dispose()
    assert [e.event.detail for e in events if e.event.action == "maintenance.overdue"] == [
        "hours:5"
    ]


async def test_worker_raises_an_alert_on_a_wave_with_the_limit_of_the_organisation(
    settings: Settings, migrated_url: str
) -> None:
    """ADR 0160: the loop runs the watch, and an organisation's own minimum decides."""
    configured = settings.model_copy(update={"database_url": migrated_url})
    engine = create_engine(migrated_url)
    uow = SqlUnitOfWork(engine)
    clock = FixedClock(NOW)
    try:
        async with uow.locked() as tx:
            organisation = await tx.add_organisation(Organisation(0, "Acme", "acme"))
            group = await tx.add_group(
                make_group(id=0, organisation_id=organisation.id, slug="balie")
            )
            await tx.add_schedule_rule(group.id, ScheduleRule(weekday=0, window=window(capacity=9)))
            await tx.save_organisation_setting(
                organisation.id, "booking_wave_minimum", 5, clock.now()
            )
            await tx.bump_settings_version()
        service = BookingService(
            uow, FixedClock(NOW - timedelta(hours=1)), TEST_TOKEN_KEY, treatment_buffer=0
        )
        for number in range(6):  # above this organisation's 5, far under the default of 20
            await book_pending(service, contact=participant(number))

        stop = asyncio.Event()
        task = asyncio.create_task(run_worker(configured, stop, clock=clock))
        await _until(configured.worker_heartbeat_path.exists)
        stop.set()
        await asyncio.wait_for(task, timeout=DEADLINE)

        async with uow.read() as tx:
            events = await tx.list_audit_events(Scope(everything=True), 50)
    finally:
        await engine.dispose()
    assert [
        (e.event.group, e.event.detail) for e in events if e.event.action == BOOKING_WAVE_EVENT
    ] == [("balie", "count:6,usual:0")]


async def test_worker_records_what_it_finds_about_the_public_address(
    settings: Settings, migrated_url: str
) -> None:
    # ADR 0064: the test settings use http, so the stored check says not_https.
    from app.domain.tls import Finding
    from app.domain.tls_check import CertificateStatus

    configured = settings.model_copy(update={"database_url": migrated_url})
    stop = asyncio.Event()
    task = asyncio.create_task(run_worker(configured, stop, clock=FixedClock()))
    await _until(configured.worker_heartbeat_path.exists)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    engine = create_engine(migrated_url)
    try:
        check = await CertificateStatus(SqlUnitOfWork(engine)).latest()
    finally:
        await engine.dispose()
    assert check is not None
    assert check.finding is Finding.NOT_HTTPS


async def test_worker_asks_the_public_address_for_the_instance_and_records_the_finding(
    settings: Settings, migrated_url: str
) -> None:
    # ADR 0086: the answer comes from another installation; the nonce was stored before asking.
    import httpx

    from app.domain.address_check import AddressStatus
    from app.domain.public_address import AddressFinding, AddressKind, nonce_hash

    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["probe"])
        return httpx.Response(200, json={"instance_id": "another-installation"})

    configured = settings.model_copy(update={"database_url": migrated_url})
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_worker(configured, stop, clock=FixedClock(), transport=httpx.MockTransport(answer))
    )
    await _until(lambda: bool(asked))
    await _until(configured.worker_heartbeat_path.exists)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    engine = create_engine(migrated_url)
    try:
        uow = SqlUnitOfWork(engine)
        checks = await AddressStatus(uow).latest()
        async with uow.read() as tx:
            events = await tx.list_audit_events(Scope(everything=True), 50)
    finally:
        await engine.dispose()
    assert checks[AddressKind.PUBLIC].finding is AddressFinding.OTHER_INSTANCE
    assert asked
    assert nonce_hash(asked[0])
    assert [e.event.reason for e in events if e.event.action == "public_address"] == [
        "other_instance"
    ]


async def test_worker_leaves_the_public_address_alone_when_the_probe_is_switched_off(
    settings: Settings, migrated_url: str
) -> None:
    import httpx

    from app.domain.address_check import AddressStatus

    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, json={"instance_id": "x"})

    configured = settings.model_copy(
        update={"database_url": migrated_url, "public_address_check_enabled": False}
    )
    stop = asyncio.Event()
    task = asyncio.create_task(
        run_worker(configured, stop, clock=FixedClock(), transport=httpx.MockTransport(answer))
    )
    await _until(configured.worker_heartbeat_path.exists)
    stop.set()
    await asyncio.wait_for(task, timeout=2)

    engine = create_engine(migrated_url)
    try:
        checks = await AddressStatus(SqlUnitOfWork(engine)).latest()
    finally:
        await engine.dispose()
    assert asked == []
    assert checks == {}


REFUSED = Finding(
    CheckArea.WEBEX,
    "webex.schedule_refused",
    CheckStatus.FAIL,
    (("host", "host@example.nl"), ("error", "rejected_400"), ("reason", "no licence")),
)


async def test_worker_checks_every_group_with_a_host_once_per_interval(
    settings: Settings, migrated_url: str
) -> None:
    # ADR 0065 step 2: the sweep checks groups with a Webex host and reports a broken chain
    # as a system event at the group; a group without a host is left alone.
    url = migrated_url
    configured = settings.model_copy(update={"database_url": url})
    clock = FixedClock()
    engine = create_engine(url)
    try:
        await seed_demo(engine)
        async with SqlUnitOfWork(engine).locked() as tx:
            demo = await tx.get_group("demo")
            assert demo is not None
            await tx.save_group(replace(demo, video_host_email="host@example.nl"))
    finally:
        await engine.dispose()
    checker = FakeChecker([REFUSED])

    stop = asyncio.Event()
    task = asyncio.create_task(
        run_worker(configured, stop, clock=clock, integrations=Integrations(checker=checker))
    )
    await _until(configured.worker_heartbeat_path.exists)
    await asyncio.sleep(0.05)  # more iterations: the clock stands still, so no second check
    stop.set()
    await asyncio.wait_for(task, timeout=DEADLINE)

    assert [slug for slug, _ in checker.calls] == ["demo"]
    engine = create_engine(url)
    try:
        async with SqlUnitOfWork(engine).read() as tx:
            check = await tx.get_group_check(demo.id)
            events = await tx.list_audit_events(Scope(everything=True), 50)
    finally:
        await engine.dispose()
    assert check is not None
    assert [f for f in check.findings if f.area is not CheckArea.WORKER] == [REFUSED]
    checks = [e.event for e in events if e.event.action == "integration.check"]
    assert [(e.actor, e.outcome, e.reason, e.message, e.organisation, e.group) for e in checks] == [
        ("system", Outcome.FAILURE, "webex.schedule_refused", "no licence", "demo", "demo")
    ]


async def test_worker_deletes_personal_data_at_the_organisations_own_period(
    settings: Settings, migrated_url: str
) -> None:
    """ADR 0149, end to end: the round plans the purge and the next loop runs it."""
    configured = settings.model_copy(update={"database_url": migrated_url})
    clock = FixedClock()
    engine = create_engine(migrated_url)
    try:
        await seed_demo(engine)
        uow = SqlUnitOfWork(engine)
        service = BookingService(uow, clock, TEST_TOKEN_KEY, treatment_buffer=0)
        slot = (await service.availability("demo", NOW.date(), NOW.date() + timedelta(days=7)))[0]
        receipt = await book_confirmed(
            service, group_slug="demo", start=slot.start, contact=ADA, locale="nl"
        )
        booking_id = receipt.booking.id or 0
        async with uow.locked() as tx:
            demo = await tx.get_organisation("demo")
            assert demo is not None
            # Everything but the purge was done in the hour that has passed.
            await tx.delete_pending_jobs(booking_id, set(JobType) - {JobType.PURGE_PII})
            await tx.save_organisation_setting(demo.id, "personal_data_retention_hours", 1, NOW)
            await tx.bump_settings_version()
        clock.advance(receipt.booking.end - clock.now() + timedelta(hours=1, minutes=1))

        async def purged() -> bool:
            async with uow.read() as tx:
                booking = await tx.get_booking(booking_id)
            return booking is not None and booking.contact is None

        stop = asyncio.Event()
        task = asyncio.create_task(run_worker(configured, stop, clock=clock))
        for _ in range(200):
            if await purged():
                break
            await asyncio.sleep(0.05)
        stop.set()
        await asyncio.wait_for(task, timeout=DEADLINE)
        assert await purged()
    finally:
        await engine.dispose()
