"""WxCC work item adapter: the request body is the contract verified in ADR 0018."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

import httpx
import pytest

from app.adapters.wxcc import (
    BUSINESS_ADDRESS,
    CHANNEL,
    DESCRIPTOR,
    FLOW,
    WORK_ITEM_FIELDS,
    WxccTasks,
    cancellation_body,
    task_body,
    task_snapshot,
)
from app.domain.calls import PROBE_KIND, ContactCenterTask, TaskSnapshot, TaskState
from app.domain.contact_center import ContactCenterKind, ContactCenterRouting
from app.domain.ports import IntegrationError
from tests.fakes.clock import FixedClock
from tests.fakes.tokens import authorized_client
from tests.support.domain import NOW, webex_routing

ITEM = ContactCenterTask(
    reference="OP-000123",
    first_name="Ada",
    start_label="5 jan 2026, 09:00",
    group_name="Demo: videogesprek",
    meeting_link="https://site.webex.com/m/1",
    kind="scheduled",
    routing=webex_routing("openplanner@example.biz", "openplanner-video"),
    routing_value="demo",
)


def test_task_body_matches_the_create_task_v2_contract() -> None:
    body = task_body(ITEM, "alias-1", 1767600000000)

    assert body == {
        "origin": {"address": "OP-000123", "name": "Ada", "type": "customerAddress"},
        "destination": {"address": "openplanner@example.biz", "type": "businessAddress"},
        "flowSettings": {"openplannerGroup": "demo"},
        "channelProperties": {
            "channelType": "workItem",
            "channel": "openplanner-video",
            "message": {
                "aliasId": "alias-1",
                "direction": "inbound",
                "type": "work-item-form",
                "workItemData": {
                    "bookingReference": "OP-000123",
                    "firstName": "Ada",
                    "startTime": "5 jan 2026, 09:00",
                    "groupName": "Demo: videogesprek",
                    "meetingLink": "https://site.webex.com/m/1",
                    "kind": "scheduled",
                    "openplannerGroup": "demo",
                },
                "timestampEpoch": 1767600000000,
            },
        },
    }
    # Limits from the spec: at most 50 fields, values up to 1024 bytes.
    data = body["channelProperties"]["message"]["workItemData"]  # type: ignore[index]
    assert tuple(data) == (
        *WORK_ITEM_FIELDS,
        "openplannerGroup",
    )  # the schema check in wxcc-config-check uses these
    assert len(data) <= 50
    assert all(len(str(v).encode()) <= 1024 for v in data.values())


def test_the_descriptor_states_what_wxcc_needs_per_group() -> None:
    assert DESCRIPTOR.kind is ContactCenterKind.WEBEX_CC
    assert DESCRIPTOR.required == {BUSINESS_ADDRESS, CHANNEL}
    assert DESCRIPTOR.routing_value_max_length == 512  # flowSettings values up to 512 bytes
    assert {s.name: s.max_length for s in DESCRIPTOR.attributes} == {
        BUSINESS_ADDRESS: 255,
        CHANNEL: 255,
        FLOW: 255,
    }
    assert FLOW not in DESCRIPTOR.required  # empty: OpenPlanner's flow (ADR 0132 point 6)


def test_a_task_without_a_complete_routing_is_refused_before_it_is_sent() -> None:
    incomplete = replace(ITEM, routing=webex_routing(channel=None))
    with pytest.raises(IntegrationError, match="not_ready"):
        task_body(incomplete, "alias-1", 1)


def _tasks(handler: Callable[[httpx.Request], httpx.Response]) -> WxccTasks:
    return WxccTasks(authorized_client(handler), "https://api.wxcc-eu1.cisco.com", FixedClock(NOW))


async def test_task_is_created_and_its_id_returned() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            202,
            json={
                "meta": {"orgId": "cb5901fb-ab66-4377-a7bc-5f0b21896952"},
                "data": {"id": "141897a0-6212-49be-be9d-4823ab1e4dc7"},
            },
        )

    task_id = await _tasks(handler).create_task(ITEM)

    assert task_id == "141897a0-6212-49be-be9d-4823ab1e4dc7"
    assert seen[0].url.path == "/v2/tasks"
    body = json.loads(seen[0].content)
    assert body["channelProperties"]["message"]["timestampEpoch"] == int(NOW.timestamp() * 1000)


async def test_schema_violation_is_not_retried() -> None:
    tasks = _tasks(lambda request: httpx.Response(400, json={"error": "INVALID_CONTENT"}))

    with pytest.raises(IntegrationError) as error:
        await tasks.create_task(ITEM)
    assert (error.value.code, error.value.retryable) == ("rejected_400", False)


async def test_end_task_calls_the_end_task_api() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202, json={"data": {"id": "141897a0"}})

    await _tasks(handler).end_task("141897a0-6212-49be-be9d-4823ab1e4dc7")

    assert (seen[0].method, seen[0].url.path) == (
        "POST",
        "/v1/tasks/141897a0-6212-49be-be9d-4823ab1e4dc7/end",
    )


async def test_end_task_without_the_agent_scope_is_not_retried() -> None:
    # Recorded: a Service App token without cjp:user gets 403 from End Task.
    tasks = _tasks(lambda request: httpx.Response(403, json={"error": {"key": "403"}}))

    with pytest.raises(IntegrationError) as error:
        await tasks.end_task("141897a0-6212-49be-be9d-4823ab1e4dc7")
    assert (error.value.code, error.value.retryable) == ("rejected_403", False)


async def test_a_task_id_cannot_change_the_path() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202)

    await _tasks(handler).end_task("../v2/subscriptions")

    assert seen[0].url.raw_path == b"/v1/tasks/..%2Fv2%2Fsubscriptions/end"


def test_cancellation_message_carries_the_reference_only() -> None:
    body = cancellation_body("openplanner-video", "OP-000123", "alias-2", 1767600000000)

    assert body == {
        "channelProperties": {
            "channelType": "workItem",
            "channel": "openplanner-video",
            "message": {
                "aliasId": "alias-2",
                "direction": "inbound",
                "type": "work-item-form",
                "workItemData": {"bookingReference": "OP-000123", "kind": "cancelled"},
                "timestampEpoch": 1767600000000,
            },
        },
    }


async def test_mark_cancelled_appends_a_task_message() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(202, json={"data": {"id": "event-1"}})

    await _tasks(handler).mark_cancelled("141897a0", "OP-000123", ITEM.routing)

    assert seen[0].url.path == "/v2/tasks/141897a0/messages"
    message = json.loads(seen[0].content)["channelProperties"]["message"]
    assert message["workItemData"] == {"bookingReference": "OP-000123", "kind": "cancelled"}


@pytest.mark.parametrize("routing", [None, webex_routing(channel=None)])
async def test_a_task_is_not_marked_without_the_channel_it_was_made_on(
    routing: ContactCenterRouting | None,
) -> None:
    tasks = _tasks(lambda request: pytest.fail("nothing may be sent"))

    with pytest.raises(IntegrationError) as error:
        await tasks.mark_cancelled("141897a0", "OP-000123", routing)
    assert (error.value.code, error.value.retryable) == ("not_ready", False)


async def test_only_a_refused_probe_keeps_the_platforms_reason_without_its_link() -> None:
    """Recorded 2026-12-21: the task API says why in ``errorMessage``."""
    said = f"Missing required field 'origin.address'. {ITEM.meeting_link}"
    tasks = _tasks(lambda request: httpx.Response(400, json={"errorMessage": said}))

    with pytest.raises(IntegrationError) as probe:
        await tasks.create_task(replace(ITEM, kind=PROBE_KIND))
    with pytest.raises(IntegrationError) as booking:
        await tasks.create_task(ITEM)

    assert "origin.address" in (probe.value.reason or "")
    assert ITEM.meeting_link not in (probe.value.reason or "")
    assert not booking.value.reason


async def test_read_task_keeps_only_state_status_and_last_change() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "data": {
                    "id": "task-1",
                    "status": "Connected",
                    "lastUpdatedTime": 1767600600000,
                    "owner": {"name": "Agent Name", "email": "agent@example.nl"},
                    "workItemData": {"firstName": "Ada"},
                }
            },
        )

    snapshot = await _tasks(handler).read_task("task-1")

    assert seen[0].method == "GET"
    assert seen[0].url.path == "/v1/tasks/task-1"
    assert snapshot == TaskSnapshot(
        TaskState.CONNECTED, "connected", datetime(2026, 1, 5, 8, 10, tzinfo=UTC)
    )


@pytest.mark.parametrize(
    ("status", "state"),
    [("new", TaskState.QUEUED), ("ended", TaskState.ENDED), ("weird", TaskState.NONE)],
)
def test_wxcc_status_words_map_to_task_states(status: str, state: TaskState) -> None:
    snapshot = task_snapshot({"data": {"status": status}})

    assert (snapshot.state, snapshot.status, snapshot.changed_at) == (state, status, None)


async def test_a_task_wxcc_does_not_know_is_none_and_other_refusals_raise() -> None:
    unknown = _tasks(lambda request: httpx.Response(404, json={"error": "not found"}))
    refused = _tasks(lambda request: httpx.Response(403, json={"error": "forbidden"}))

    assert (await unknown.read_task("gone")).state is TaskState.NONE
    with pytest.raises(IntegrationError) as error:
        await refused.read_task("task-1")
    assert error.value.code == "rejected_403"
