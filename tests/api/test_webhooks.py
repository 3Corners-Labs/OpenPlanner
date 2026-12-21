"""Webhook endpoints: verified before parsed, unknown events acknowledged, events recorded."""

import json
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import structlog.testing
from pydantic import SecretStr

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.config import Settings
from app.domain.audit import Category
from app.domain.authorization import Scope
from app.domain.booking import MeetingRef
from app.domain.calls import CallState, TaskState
from app.domain.contact_center import ContactCenterKind, ContactCenterTaskRef
from app.domain.services import BookingService
from app.domain.webhook_replay import body_identity, replay_key, scope_of
from tests.fakes.clock import FixedClock
from tests.support.app_client import app_client
from tests.support.database import migrated_database
from tests.support.domain import NOW, TEST_TOKEN_KEY, book
from tests.support.seed_rows import seed_group
from tests.support.webhooks import SECRET, sign, timestamp, wxcc_body


@pytest.fixture
def database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    return migrated_database(tmp_path, monkeypatch, "webhooks")


@pytest.fixture
async def booking_id(database_url: str) -> int:
    engine = create_engine(database_url)
    await seed_group(engine, slug="balie")
    uow = SqlUnitOfWork(engine)
    receipt = await book(BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0))
    booking_id = receipt.booking.id or 0
    async with uow.locked() as tx:
        await tx.save_meeting(
            booking_id, MeetingRef("meeting-1", "https://site.webex.com/m/1"), connection=None
        )
        await tx.save_task(booking_id, ContactCenterTaskRef("task-1", ContactCenterKind.WEBEX_CC))
    await engine.dispose()
    return booking_id


@pytest.fixture
async def client(settings: Settings, database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    configured = settings.model_copy(
        update={
            "database_url": database_url,
            "webex_webhook_secret": SecretStr(SECRET),
            "wxcc_webhook_secret": SecretStr(SECRET),
        }
    )
    async with app_client(configured, FixedClock(NOW)) as client:
        yield client


async def _status(database_url: str, booking_id: int) -> tuple[CallState, TaskState, int]:
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        status = await tx.get_call_status(booking_id)
        events = await tx.get_booking_events(booking_id)
    await engine.dispose()
    assert status is not None
    return status.call, status.task, len(events)


async def test_wxcc_event_is_recorded(
    client: httpx.AsyncClient, booking_id: int, database_url: str
) -> None:
    body = wxcc_body("task:connected", at=NOW)

    response = await client.post(
        "/webhooks/wxcc",
        content=body,
        headers={"x-webexcc-signature": sign(body), "x-webexcc-timestamp": timestamp(body)},
    )

    assert response.status_code == 204
    assert (await _status(database_url, booking_id))[1] is TaskState.CONNECTED


async def test_the_neutral_route_records_a_wxcc_event_like_the_alias(
    client: httpx.AsyncClient, booking_id: int, database_url: str
) -> None:
    """ADR 0032 point 6: ``/webhooks/contact-center/webex_cc``, with ``/webhooks/wxcc`` as alias."""
    body = wxcc_body("task:connected", at=NOW)
    headers = {"x-webexcc-signature": sign(body), "x-webexcc-timestamp": timestamp(body)}

    with structlog.testing.capture_logs() as logs:
        response = await client.post(
            "/webhooks/contact-center/webex_cc", content=body, headers=headers
        )

    assert response.status_code == 204
    _, task, events = await _status(database_url, booking_id)
    assert task is TaskState.CONNECTED
    logged = [e for e in logs if e["event"] == "webhook.contact_center"]
    assert [(e["platform"], e["kind"], e["outcome"], e["origin"]) for e in logged] == [
        ("webex_cc", "task_connected", "recorded", "none")
    ]
    # The alias shares the event keys: the same event delivered there is a duplicate.
    again = await client.post("/webhooks/wxcc", content=body, headers=headers)
    assert again.status_code == 204
    assert (await _status(database_url, booking_id))[2] == events


@pytest.mark.parametrize(
    "origin", ["OP-000123", {"address": "OP-000123", "name": "Ada"}, {"id": "OP-000123"}]
)
async def test_the_log_says_whether_an_event_carried_the_origin_never_which(
    origin: object, client: httpx.AsyncClient, booking_id: int
) -> None:
    """Checklist G15 (ADR 0121 step 29): the operator reads ``origin`` on the test host."""
    body = wxcc_body("task:connected", at=NOW, origin=origin)
    headers = {"x-webexcc-signature": sign(body), "x-webexcc-timestamp": timestamp(body)}

    with structlog.testing.capture_logs() as logs:
        await client.post("/webhooks/contact-center/webex_cc", content=body, headers=headers)

    [logged] = [e for e in logs if e["event"] == "webhook.contact_center"]
    assert logged["origin"] == "reference"
    assert "OP-000123" not in str(logs)
    assert "Ada" not in str(logs)


async def test_a_platform_without_an_adapter_does_not_exist(client: httpx.AsyncClient) -> None:
    body = wxcc_body("task:connected", at=NOW)
    headers = {"x-webexcc-signature": sign(body), "x-webexcc-timestamp": timestamp(body)}

    for kind in ("genesys", "WEBEX_CC", "webex_cc%2F..", "wxcc"):
        response = await client.post(
            f"/webhooks/contact-center/{kind}", content=body, headers=headers
        )
        assert response.status_code == 404, kind


async def test_a_forged_event_on_the_neutral_route_is_refused(client: httpx.AsyncClient) -> None:
    body = wxcc_body("task:connected", at=NOW)

    response = await client.post(
        "/webhooks/contact-center/webex_cc",
        content=body,
        headers={"x-webexcc-signature": "0" * 64, "x-webexcc-timestamp": timestamp(body)},
    )

    assert response.status_code == 401


async def test_webex_event_is_recorded(
    client: httpx.AsyncClient, booking_id: int, database_url: str
) -> None:
    body = json.dumps(
        {
            "resource": "meetings",
            "event": "started",
            "data": {"id": "meeting-1_I_1", "meetingSeriesId": "meeting-1"},
        }
    ).encode()

    response = await client.post(
        "/webhooks/webex", content=body, headers={"x-spark-signature": sign(body, "sha1")}
    )

    assert response.status_code == 204
    assert (await _status(database_url, booking_id))[0] is CallState.IN_PROGRESS


async def test_forged_or_stale_webhooks_are_refused(
    client: httpx.AsyncClient, booking_id: int
) -> None:
    body = wxcc_body("task:connected", at=NOW)
    stale = wxcc_body("task:connected", at=NOW.replace(hour=7))

    forged = await client.post(
        "/webhooks/wxcc",
        content=body,
        headers={"x-webexcc-signature": "0" * 64, "x-webexcc-timestamp": timestamp(body)},
    )
    replayed = await client.post(
        "/webhooks/wxcc",
        content=stale,
        headers={"x-webexcc-signature": sign(stale), "x-webexcc-timestamp": timestamp(stale)},
    )
    webex = await client.post(
        "/webhooks/webex", content=b"{}", headers={"x-spark-signature": "bad"}
    )

    assert (forged.status_code, replayed.status_code, webex.status_code) == (401, 401, 401)


async def test_a_flood_of_forged_webhooks_is_one_security_event_per_source(
    client: httpx.AsyncClient, database_url: str
) -> None:
    # ADR 0034, AU-4: global security events, deduplicated per window; nothing from the request.
    for _ in range(20):
        response = await client.post(
            "/webhooks/webex",
            content=b'{"email": "a@example.org"}',
            headers={"x-spark-signature": "bad"},
        )
        assert response.status_code == 401
    body = wxcc_body("task:connected", at=NOW)
    await client.post(
        "/webhooks/wxcc",
        content=body,
        headers={"x-webexcc-signature": "0" * 64, "x-webexcc-timestamp": timestamp(body)},
    )

    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        entries = await tx.list_audit_events(Scope(everything=True))
    await engine.dispose()
    events = sorted((e.event for e in entries), key=lambda e: e.detail)
    assert [(e.action, e.reason, e.detail.split(",")[0]) for e in events] == [
        ("webhook.rejected", "invalid_signature", "source:webex"),
        ("webhook.rejected", "invalid_signature", "source:wxcc"),
    ]
    # ADR 0053: the caller as a pseudonym, never the address.
    clients = {e.detail.split(",")[1] for e in events}
    assert len(clients) == 1
    assert re.fullmatch(r"client:[0-9a-f]{16}", clients.pop())
    assert all(e.category is Category.SECURITY and e.organisation is None for e in events)


async def test_unknown_tasks_are_acknowledged_and_ignored(
    client: httpx.AsyncClient, booking_id: int, database_url: str
) -> None:
    body = wxcc_body("task:ended", at=NOW)
    body = body.replace(b'"task-1"', b'"someone-else"')

    response = await client.post(
        "/webhooks/wxcc",
        content=body,
        headers={"x-webexcc-signature": sign(body), "x-webexcc-timestamp": timestamp(body)},
    )

    assert response.status_code == 204


async def test_oversized_bodies_are_refused(client: httpx.AsyncClient) -> None:
    response = await client.post("/webhooks/webex", content=b"x" * (65 * 1024))

    assert response.status_code == 413


async def test_without_a_secret_the_endpoints_do_not_exist(
    settings: Settings, database_url: str
) -> None:
    async with app_client(settings.model_copy(update={"database_url": database_url})) as client:
        assert (await client.post("/webhooks/wxcc", content=b"{}")).status_code == 404
        neutral = await client.post("/webhooks/contact-center/webex_cc", content=b"{}")
        assert neutral.status_code == 404
        assert (await client.post("/webhooks/webex", content=b"{}")).status_code == 404


async def test_signed_but_malformed_bodies_are_a_400(client: httpx.AsyncClient) -> None:
    from datetime import UTC, datetime

    for body in (b"not json", b"[1, 2]"):
        webex = await client.post(
            "/webhooks/webex", content=body, headers={"x-spark-signature": sign(body, "sha1")}
        )
        assert webex.status_code == 400
    listing = json.dumps([{"comciscotimestamp": 1}]).encode()
    wxcc = await client.post(
        "/webhooks/wxcc",
        content=listing,
        headers={
            "x-webexcc-signature": sign(listing),
            "x-webexcc-timestamp": str(int(datetime.now(UTC).timestamp() * 1000)),
        },
    )
    assert wxcc.status_code == 401  # not an object: never authentic


async def test_a_replayed_participant_event_counts_once(
    client: httpx.AsyncClient, booking_id: int, database_url: str
) -> None:
    body = json.dumps(
        {
            "resource": "meetingParticipants",
            "event": "joined",
            "data": {
                "id": "meeting-1_I_1_p-1",
                "meetingId": "meeting-1",
                "joinedTime": "2026-01-05T08:01:00Z",
            },
        }
    ).encode()
    headers = {"x-spark-signature": sign(body, "sha1")}

    first = await client.post("/webhooks/webex", content=body, headers=headers)
    replay = await client.post("/webhooks/webex", content=body, headers=headers)

    assert (first.status_code, replay.status_code) == (204, 204)
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        status = await tx.get_call_status(booking_id)
        events = await tx.get_booking_events(booking_id)
    await engine.dispose()
    assert status is not None
    assert status.participants == 1
    assert len(events) == 1


async def test_a_webex_event_logs_the_meeting_id(
    client: httpx.AsyncClient, booking_id: int
) -> None:
    """Support can follow a meeting through the logs by its id (not personal data)."""
    body = json.dumps(
        {
            "resource": "meetings",
            "event": "ended",
            "data": {"id": "meeting-1_I_1", "meetingSeriesId": "meeting-1"},
        }
    ).encode()

    with structlog.testing.capture_logs() as events:
        await client.post(
            "/webhooks/webex", content=body, headers={"x-spark-signature": sign(body, "sha1")}
        )

    logged = [e for e in events if e["event"] == "webhook.webex"]
    assert [(e["meeting_id"], e["outcome"]) for e in logged] == [("meeting-1", "recorded")]


async def test_a_replayed_wxcc_event_changes_the_timeline_once_and_is_noted(
    client: httpx.AsyncClient, booking_id: int, database_url: str
) -> None:
    """ADR 0082 point 5: WxCC events are deduplicated; the last one is noted per platform."""
    body = wxcc_body("task:connected", at=NOW)
    headers = {"x-webexcc-signature": sign(body), "x-webexcc-timestamp": timestamp(body)}
    await client.post("/webhooks/wxcc", content=body, headers=headers)
    _, _, before = await _status(database_url, booking_id)
    with structlog.testing.capture_logs() as logs:
        second = await client.post("/webhooks/wxcc", content=body, headers=headers)
    assert second.status_code == 204
    assert (await _status(database_url, booking_id))[2] == before
    assert any(line.get("outcome") == "duplicate" for line in logs)
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        inbound = await tx.get_inbound_events()
    await engine.dispose()
    # The first is noted; the replay seconds later is not written again (NOTE_EVERY).
    assert [(e.platform.value, e.kind, e.outcome) for e in inbound] == [
        ("wxcc", "task:connected", "recorded")
    ]


def _without_an_id(body: bytes) -> bytes:
    """The same WxCC event as ``body`` without its CloudEvent id: nothing of its own to key on."""
    event = json.loads(body)
    del event["id"]
    return json.dumps(event).encode()


def _remembered_as(body: bytes) -> str:
    """The key under which the installation's address remembers ``body``'s event (WxCC)."""
    return replay_key("wxcc", scope_of(None), body_identity(body))


async def test_a_signed_body_without_an_id_sent_twice_is_one_event(
    client: httpx.AsyncClient, booking_id: int, database_url: str
) -> None:
    """ADR 0124 point 7: no identifier of its own, so the verified body is what is remembered."""
    body = _without_an_id(wxcc_body("task:connected", at=NOW))
    headers = {"x-webexcc-signature": sign(body), "x-webexcc-timestamp": timestamp(body)}
    other = _without_an_id(wxcc_body("task:ended", at=NOW))
    other_headers = {"x-webexcc-signature": sign(other), "x-webexcc-timestamp": timestamp(other)}

    with structlog.testing.capture_logs() as first_logs:
        first = await client.post("/webhooks/wxcc", content=body, headers=headers)
    _, _, once = await _status(database_url, booking_id)
    with structlog.testing.capture_logs() as replay_logs:
        replay = await client.post("/webhooks/wxcc", content=body, headers=headers)
    different = await client.post("/webhooks/wxcc", content=other, headers=other_headers)

    assert (first.status_code, replay.status_code, different.status_code) == (204, 204, 204)
    outcomes = [
        [e["outcome"] for e in logs if e["event"] == "webhook.contact_center"]
        for logs in (first_logs, replay_logs)
    ]
    assert outcomes == [["recorded"], ["duplicate"]]  # a replay is traceable in the log
    assert (await _status(database_url, booking_id))[2] == once + 1  # only the other one counts
    engine = create_engine(database_url)
    async with SqlUnitOfWork(engine).read() as tx:
        remembered = await tx.webhook_event_seen("wxcc", _remembered_as(body))
        raw = await tx.webhook_event_seen("wxcc", body.decode())
    await engine.dispose()
    assert (remembered, raw) == (True, False)  # a digest of the body, never the body


async def test_a_webex_event_without_an_id_is_remembered_by_its_body_too(
    client: httpx.AsyncClient, booking_id: int, database_url: str
) -> None:
    body = json.dumps(
        {"resource": "meetingParticipants", "event": "joined", "data": {"meetingId": "meeting-1"}}
    ).encode()
    headers = {"x-spark-signature": sign(body, "sha1")}

    await client.post("/webhooks/webex", content=body, headers=headers)
    await client.post("/webhooks/webex", content=body, headers=headers)

    assert (await _status(database_url, booking_id))[2] == 1
