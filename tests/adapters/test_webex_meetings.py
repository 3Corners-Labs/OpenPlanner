"""Webex Meetings adapter against recorded responses (contract: docs/webhooks.md)."""

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from structlog.testing import capture_logs

from app.adapters.webex_meetings import SchedulingRefusal, WebexMeetings, guest_token_request
from app.domain.booking import MeetingRef
from app.domain.calls import CallState, MeetingRequest, MeetingStatus
from app.domain.guest_access import GuestAccess
from app.domain.ports import IntegrationError
from app.domain.scheduling_refusal import RefusalCause
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeRequestLog
from tests.fakes.tokens import authorized_client
from tests.support.domain import NOW, SLOT_0900
from tests.support.meetings import REQUEST

CREATED = {  # recorded shape of POST /v1/meetings (trimmed)
    "id": "870f51ff287b41be84648412901e0402",
    "meetingNumber": "25869964567",
    "title": "Videogesprek Demo",
    "webLink": "https://site.webex.com/site/j.php?MTID=m12345",
    "hostEmail": "host@example.nl",
}


def _meetings(
    handler: Callable[[httpx.Request], httpx.Response], now: datetime = NOW
) -> WebexMeetings:
    return WebexMeetings(authorized_client(handler), "https://webexapis.com/v1", FixedClock(now))


async def test_a_direct_call_is_sent_in_whole_seconds_from_now() -> None:
    """Webex refuses microseconds and a start over a minute ago (ADR 0072)."""
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=CREATED)

    started = SLOT_0900 + timedelta(seconds=3, microseconds=473110)  # a direct call: "now"
    direct = MeetingRequest(
        "Videogesprek Demo", started, started + timedelta(minutes=30), "Europe/Amsterdam", "h@x.nl"
    )
    retry = started + timedelta(minutes=1, seconds=2)  # the worker's first retry (ADR 0019)

    await _meetings(handler, now=started).create_meeting(direct)
    await _meetings(handler, now=retry).create_meeting(direct)

    assert (seen[0]["start"], seen[0]["end"]) == (
        "2026-01-05T09:00:03+01:00",
        "2026-01-05T09:30:03+01:00",
    )
    assert seen[1]["start"] == "2026-01-05T09:01:05+01:00"  # moved to now, end unchanged
    assert seen[1]["end"] == "2026-01-05T09:30:03+01:00"


async def test_meeting_is_created_with_the_agreed_defaults() -> None:
    seen: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=CREATED)

    meeting = await _meetings(handler).create_meeting(REQUEST)

    assert meeting == MeetingRef("870f51ff287b41be84648412901e0402", CREATED["webLink"])
    body = seen[0]
    assert body["hostEmail"] == "host@example.nl"
    assert body["allowAnyUserToBeCoHost"] is True
    assert body["enabledJoinBeforeHost"] is False
    assert body["unlockedMeetingJoinSecurity"] == "allowJoinWithLobby"
    assert body["sendEmail"] is False
    assert body["meetingOptions"] == {
        "enabledChat": True,
        "enabledVideo": True,
        "enabledFileTransfer": False,
    }
    # In the group's time zone: Webex refuses a zone that does not match the offset (ADR 0065).
    assert (body["start"], body["end"]) == (
        "2026-01-05T09:00:00+01:00",
        "2026-01-05T09:30:00+01:00",
    )
    assert body["timezone"] == "Europe/Amsterdam"


async def test_a_meeting_for_the_call_page_is_created_without_the_platforms_chat() -> None:
    """ADR 0123 point 8: our own chat sits beside the page, so the platform's is off for all."""
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=CREATED)

    await _meetings(handler).create_meeting(replace(REQUEST, chat_enabled=False))
    await _meetings(handler).create_meeting(REQUEST)

    quiet, as_before = seen
    assert quiet["meetingOptions"] == {
        "enabledChat": False,
        "enabledVideo": True,
        "enabledFileTransfer": False,
    }
    assert quiet["attendeePrivileges"] == {
        "enabledChatHost": False,
        "enabledChatOtherParticipants": False,
    }
    # Everything else is the booking's meeting: lobby, cohost, host.
    kept = {k: v for k, v in quiet.items() if k not in ("meetingOptions", "attendeePrivileges")}
    assert kept == {
        k: v for k, v in as_before.items() if k not in ("meetingOptions", "attendeePrivileges")
    }
    # A meeting for any other service is created exactly as before.
    assert as_before["meetingOptions"]["enabledChat"] is True
    assert as_before["attendeePrivileges"] == {
        "enabledChatHost": True,
        "enabledChatOtherParticipants": True,
    }


async def test_a_trial_meeting_without_chat_keeps_its_entry_before_the_host() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json=CREATED)

    await _meetings(handler).create_meeting(
        replace(REQUEST, join_before_host=True, chat_enabled=False)
    )

    assert seen[0]["enabledJoinBeforeHost"] is True
    assert seen[0]["unlockedMeetingJoinSecurity"] == "allowJoin"
    assert seen[0]["meetingOptions"]["enabledChat"] is False


@pytest.mark.parametrize(("answer", "expected"), [(True, True), (False, False), (None, None)])
async def test_the_captions_probe_reads_back_what_the_site_kept(
    answer: bool | None, expected: bool | None
) -> None:
    seen: list[dict[str, Any]] = []
    options = {} if answer is None else {"enabledClosedCaptions": answer}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={**CREATED, "meetingOptions": options})

    probe = await _meetings(handler).probe_meeting(replace(REQUEST, closed_captions=True))

    assert seen[0]["meetingOptions"]["enabledClosedCaptions"] is True  # asked for
    assert probe.captions is expected


async def test_a_booking_never_asks_for_captions_and_an_odd_answer_is_not_an_answer() -> None:
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(
            200, json={**CREATED, "meetingOptions": {"enabledClosedCaptions": "yes"}}
        )

    probe = await _meetings(handler).probe_meeting(REQUEST)

    assert "enabledClosedCaptions" not in seen[0]["meetingOptions"]
    assert probe.captions is None  # a string is no verdict


async def test_deleting_a_meeting_that_is_gone_is_fine() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(404)

    await _meetings(handler).delete_meeting("m-1", "host@example.nl")

    assert calls[0].method == "DELETE"
    assert calls[0].url.path == "/v1/meetings/m-1"
    assert calls[0].url.params["hostEmail"] == "host@example.nl"


async def test_unexpected_answer_is_not_retried() -> None:
    meetings = _meetings(lambda request: httpx.Response(200, json={"id": "x"}))

    with pytest.raises(IntegrationError, match="unexpected_response"):
        await meetings.create_meeting(REQUEST)


async def test_a_refused_meeting_logs_and_carries_webexs_reason() -> None:
    body = {"message": "Invalid hostEmail.", "trackingId": "ROUTER_789"}
    meetings = _meetings(lambda request: httpx.Response(400, json=body))

    with capture_logs() as logs, pytest.raises(IntegrationError, match="rejected_400") as error:
        await meetings.create_meeting(REQUEST)

    refused = next(entry for entry in logs if entry["event"] == "integration.refused")
    assert (refused["reason"], refused["tracking_id"]) == ("Invalid hostEmail.", "ROUTER_789")
    assert error.value.reason == "Invalid hostEmail."  # ADR 0065: shown on the timeline


async def test_a_trial_meeting_differs_only_in_who_may_enter_first() -> None:
    from dataclasses import replace

    from app.adapters.webex_meetings import meeting_body

    booking = meeting_body(REQUEST, NOW)
    trial = meeting_body(replace(REQUEST, join_before_host=True), NOW)

    assert trial["enabledJoinBeforeHost"] is True
    assert trial["enableConnectAudioBeforeHost"] is True
    assert trial["unlockedMeetingJoinSecurity"] == "allowJoin"
    same = {k: v for k, v in trial.items() if k in booking and trial[k] == booking[k]}
    assert same["hostEmail"] == "host@example.nl"
    assert same["meetingOptions"] == booking["meetingOptions"]
    assert same["sendEmail"] is False
    assert same["allowAnyUserToBeCoHost"] is True
    assert "enableConnectAudioBeforeHost" not in booking


def test_a_short_appointment_asks_webex_for_its_shortest_meeting() -> None:
    from app.adapters.webex_meetings import meeting_body

    five = replace(REQUEST, end=REQUEST.start + timedelta(minutes=5))

    body = meeting_body(five, NOW)

    # Webex refuses a meeting under ten minutes; the call itself may end after five.
    assert body["start"] == "2026-01-05T09:00:00+01:00"
    assert body["end"] == "2026-01-05T09:10:00+01:00"


def test_a_direct_call_made_a_second_late_still_asks_for_ten_minutes() -> None:
    from app.adapters.webex_meetings import meeting_body

    booked = datetime(2026, 1, 5, 8, 0, 0, 709_000, tzinfo=UTC)
    direct = replace(REQUEST, start=booked, end=booked + timedelta(minutes=10))

    body = meeting_body(direct, booked + timedelta(milliseconds=600))

    # The meeting starts when it is made (09:00:01), so the slot's own end would be 9 min 59 s.
    assert body["start"] == "2026-01-05T09:00:01+01:00"
    assert body["end"] == "2026-01-05T09:10:01+01:00"


def test_a_longer_appointment_keeps_its_own_end() -> None:
    from app.adapters.webex_meetings import meeting_body

    body = meeting_body(REQUEST, NOW)

    assert (body["start"], body["end"]) == (
        "2026-01-05T09:00:00+01:00",
        "2026-01-05T09:30:00+01:00",
    )


# Shapes of GET /v1/meetings/{id} and GET /v1/meetingParticipants (trimmed to the fields the
# adapter reads, plus the personal ones it must ignore), written from the Webex reference.
MEETING_IN_PROGRESS = {"id": "m-1", "state": "inProgress", "hostEmail": "host@example.nl"}
PARTICIPANTS = {
    "items": [
        {  # the agent: cohost, in the call
            "id": "p-1",
            "host": False,
            "coHost": True,
            "displayName": "Mo Medewerker",
            "email": "mo@example.nl",
            "state": "joined",
            "joinedTime": "2026-01-05T08:00:40Z",
        },
        {  # the participant, in the call
            "id": "p-2",
            "host": False,
            "coHost": False,
            "displayName": "Ada Lovelace",
            "email": "ada@example.org",
            "state": "joined",
            "joinedTime": "2026-01-05T08:01:10Z",
        },
        {  # a guest still in the lobby
            "id": "p-3",
            "displayName": "Grace Hopper",
            "email": "grace@example.org",
            "state": "lobby",
        },
        {  # someone who left
            "id": "p-4",
            "displayName": "Alan Turing",
            "state": "end",
            "joinedTime": "2026-01-05T08:00:50Z",
            "leftTime": "2026-01-05T08:05:00Z",
        },
    ]
}


def _status_handler(
    meeting: dict[str, object], participants: dict[str, object] | None = None
) -> tuple[Callable[[httpx.Request], httpx.Response], list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/v1/meetingParticipants":
            if participants is None:
                return httpx.Response(404, json={"message": "Not found", "trackingId": "T"})
            return httpx.Response(200, json=participants)
        return httpx.Response(200, json=meeting)

    return handler, seen


async def test_a_running_meeting_is_reported_as_counts_and_whether_the_agent_joined() -> None:
    handler, seen = _status_handler(MEETING_IN_PROGRESS, PARTICIPANTS)

    status = await _meetings(handler).meeting_status("m-1", "host@example.nl")

    assert status == MeetingStatus(
        CallState.IN_PROGRESS,
        participants=2,
        host_joined=True,
        started_at=datetime(2026, 1, 5, 8, 0, 40, tzinfo=UTC),
    )
    assert [r.url.path for r in seen] == ["/v1/meetings/m-1", "/v1/meetingParticipants"]
    assert all(r.method == "GET" for r in seen)
    assert all(r.url.params["hostEmail"] == "host@example.nl" for r in seen)
    assert seen[1].url.params["meetingId"] == "m-1"
    for personal in ("Ada", "Lovelace", "ada@example.org", "Grace", "mo@example.nl"):
        assert personal not in repr(status)


async def test_a_meeting_that_has_not_started_needs_no_participant_list() -> None:
    handler, seen = _status_handler({"id": "m-1", "state": "scheduled"})

    status = await _meetings(handler).meeting_status("m-1", "host@example.nl")

    assert status == MeetingStatus(CallState.SCHEDULED)
    assert [r.url.path for r in seen] == ["/v1/meetings/m-1"]


@pytest.mark.parametrize("state", ["ended", "missed", "expired"])
async def test_an_ended_meeting_has_nobody_in_it_and_the_last_leave_as_its_end(state: str) -> None:
    participants = {
        "items": [PARTICIPANTS["items"][0] | {"state": "end", "leftTime": "2026-01-05T08:29:00Z"}]
    }  # type: ignore[index]
    handler, _ = _status_handler({"id": "m-1", "state": state}, participants)

    status = await _meetings(handler).meeting_status("m-1", "host@example.nl")

    assert (status.state, status.participants, status.host_joined) == (CallState.ENDED, 0, True)
    assert status.ended_at == datetime(2026, 1, 5, 8, 29, tzinfo=UTC)


async def test_a_missing_participant_list_is_an_empty_one() -> None:
    handler, _ = _status_handler({"id": "m-1", "state": "ended"}, None)

    status = await _meetings(handler).meeting_status("m-1", "host@example.nl")

    assert status == MeetingStatus(CallState.ENDED)


async def test_a_refused_status_request_carries_webexs_reason() -> None:
    body = {"message": "Meeting not found.", "trackingId": "ROUTER_1"}
    meetings = _meetings(lambda request: httpx.Response(404, json=body))

    with pytest.raises(IntegrationError, match="rejected_404") as error:
        await meetings.meeting_status("m-1", "host@example.nl")

    assert error.value.reason == "Meeting not found."
    assert error.value.retryable is False


async def test_a_timestamp_without_zone_is_read_as_utc_not_as_local_time() -> None:
    participants = {
        "items": [{"coHost": True, "state": "joined", "joinedTime": "2026-01-05T08:00:40"}]
    }
    handler, _ = _status_handler(MEETING_IN_PROGRESS, participants)

    status = await _meetings(handler).meeting_status("m-1", "host@example.nl")

    assert status.started_at == datetime(2026, 1, 5, 8, 0, 40, tzinfo=UTC)


RECORDED_GUEST = json.loads(Path(__file__).with_name("webex_guest_token.json").read_text())
"""The guest token exchange as recorded (the token is made up)."""


async def test_a_guest_token_is_asked_for_a_subject_and_a_name() -> None:
    seen: list[httpx.Request] = []
    recorded = RECORDED_GUEST["request"]

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            RECORDED_GUEST["response"]["status"], json=RECORDED_GUEST["response"]["body"]
        )

    body = recorded["body"]
    access = await _meetings(handler).guest_access(body["subject"], body["displayName"])

    assert access == GuestAccess("made-up-guest-token-0123456789", NOW + timedelta(seconds=64799))
    request = seen[0]
    assert (request.method, request.url.path) == (recorded["method"], recorded["path"])
    assert json.loads(request.content) == body
    assert guest_token_request(body["subject"], body["displayName"]) == body
    assert request.headers["authorization"].startswith("Bearer ")


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"accessToken": "t"},
        {"expiresIn": 5},
        ["x"],
        {"accessToken": "t", "expiresIn": 0},
        {"accessToken": "t", "expiresIn": -5},
        {"accessToken": "t", "expiresIn": True},
        {"accessToken": "t", "expiresIn": "64799"},
    ],
)
async def test_an_answer_without_token_or_lifetime_is_unexpected(body: object) -> None:
    meetings = _meetings(lambda request: httpx.Response(200, json=body))

    with pytest.raises(IntegrationError, match="unexpected_response"):
        await meetings.guest_access("op1-abc", "Ada")


async def test_a_guest_answer_that_is_not_json_is_unexpected_not_a_crash() -> None:
    meetings = _meetings(lambda request: httpx.Response(200, content=b"<html>gateway</html>"))

    with pytest.raises(IntegrationError, match="unexpected_response"):
        await meetings.guest_access("op1-abc", "Ada")


@pytest.mark.parametrize(
    ("status", "code"), [(403, "rejected_403"), (400, "rejected_400"), (503, "server_error")]
)
async def test_a_refusal_names_no_subject_name_or_reason(status: int, code: str) -> None:
    body = {"message": "Ada is not allowed", "trackingId": "ROUTER_1"}
    meetings = _meetings(lambda request: httpx.Response(status, json=body))

    with capture_logs() as logs, pytest.raises(IntegrationError, match=code) as error:
        await meetings.guest_access("op1-abc", "Ada")

    assert error.value.reason == ""
    assert "Ada" not in str(logs)
    assert "op1-abc" not in str(logs)


HOST_ADDRESS = "host@example.nl"


def _refusing(
    app: int = 200, host: int = 403, people: int = 200, items: list[dict[str, Any]] | None = None
) -> tuple[Callable[[httpx.Request], httpx.Response], list[httpx.Request]]:
    """A Webex that answers the reads after a refused meeting; returns it and what it was asked."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/people"):
            return httpx.Response(people, json={"items": items or []})
        status = host if "hostEmail" in request.url.params else app
        return httpx.Response(status, json={"items": []})

    return handler, seen


async def test_an_app_that_may_not_read_meetings_is_not_authorised_and_nothing_more_is_asked() -> (
    None
):
    handler, seen = _refusing(app=403)

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.NOT_AUTHORISED)
    assert [(r.method, r.url.path, dict(r.url.params)) for r in seen] == [
        ("GET", "/v1/meetings", {"max": "1"})
    ]


async def test_a_token_webex_no_longer_accepts_is_not_authorised() -> None:
    handler, _ = _refusing(app=401)

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal.cause is RefusalCause.NOT_AUTHORISED


@pytest.mark.parametrize(
    ("people", "items"), [(403, None), (200, [{"id": "p1", "siteUrls": ["acme.webex.com#host"]}])]
)
async def test_an_app_that_reads_for_the_host_lacks_only_the_write_scope(
    people: int, items: list[dict[str, Any]] | None
) -> None:
    handler, seen = _refusing(host=200, people=people, items=items)

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.WRITE_SCOPE)
    assert dict(seen[1].url.params) == {"max": "1", "hostEmail": HOST_ADDRESS}


async def test_an_account_webex_does_not_list_wins_over_a_host_read_that_worked() -> None:
    handler, _ = _refusing(host=200)

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.HOST_NOT_IN_ORGANISATION)


async def test_the_reads_do_not_count_for_the_connections_health() -> None:
    handler, _ = _refusing()
    log = FakeRequestLog()
    meetings = WebexMeetings(
        authorized_client(handler, log), "https://webexapis.com/v1", FixedClock(NOW)
    )

    await meetings.scheduling_refusal(HOST_ADDRESS)

    assert [(r.path, r.status, r.error, r.platform) for r in log.records] == [
        ("/v1/meetings", 200, "", None),
        ("/v1/meetings", 403, "", None),
        ("/v1/people", 200, "", None),
    ]


async def test_an_address_webex_lists_no_user_for_is_not_in_the_organisation() -> None:
    handler, seen = _refusing()

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.HOST_NOT_IN_ORGANISATION)
    assert (seen[-1].url.path, dict(seen[-1].url.params)) == (
        "/v1/people",
        {"email": HOST_ADDRESS, "max": "1"},
    )


@pytest.mark.parametrize(
    "person",
    [
        {"id": "p1"},
        {"id": "p1", "siteUrls": []},
        {"id": "p1", "siteUrls": ["acme.webex.com#attendee"]},
        {"id": "p1", "siteUrls": [{"siteUrl": "acme.webex.com", "accountType": "attendee"}]},
        {"id": "p1", "siteUrls": "acme.webex.com#host"},
    ],
)
async def test_a_user_without_a_host_account_on_a_site_has_no_licence(
    person: dict[str, Any],
) -> None:
    handler, _ = _refusing(items=[person])

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.HOST_NO_LICENCE)


@pytest.mark.parametrize(
    "sites",
    [
        ["acme.webex.com#host", "demo.webex.com#attendee", 7],
        [{"siteUrl": "acme.webex.com", "accountType": "host"}, {"accountType": "host"}],
    ],
)
async def test_a_host_on_a_site_names_the_site(sites: list[Any]) -> None:
    handler, _ = _refusing(items=[{"id": "p1", "siteUrls": sites}])

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.HOST_SITE, ("acme.webex.com",))


@pytest.mark.parametrize("people", [403, 404, 503])
async def test_an_account_that_cannot_be_read_leaves_the_cause_at_the_host_without_more(
    people: int,
) -> None:
    handler, _ = _refusing(people=people)

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.HOST)


async def test_a_people_answer_of_another_shape_is_not_read_as_no_user() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/people"):
            return httpx.Response(200, content=b"<html>gateway</html>")
        return httpx.Response(403 if "hostEmail" in request.url.params else 200, json={})

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.HOST)


async def test_a_webex_that_does_not_answer_the_reads_leaves_the_cause_unknown() -> None:
    handler, _ = _refusing(app=503)

    refusal = await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert refusal == SchedulingRefusal(RefusalCause.UNKNOWN)


async def test_the_reads_log_nothing_of_the_host_or_the_account() -> None:
    person = {"id": "p1", "displayName": "Ada Host", "emails": [HOST_ADDRESS]}
    handler, _ = _refusing(items=[person])

    with capture_logs() as logs:
        await _meetings(handler).scheduling_refusal(HOST_ADDRESS)

    assert HOST_ADDRESS not in str(logs)
    assert "Ada" not in str(logs)


ON_TRIAL_ACCOUNT = replace(
    REQUEST, join_before_host=True, site_url="trial.webex.com", for_one_guest=True
)


async def test_a_trial_call_on_the_trial_account_asks_for_its_site_and_a_lock_at_the_start() -> (
    None
):
    seen: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "t1", "webLink": "https://w/t1", **seen[0]})

    ref = await _meetings(handler).create_meeting(ON_TRIAL_ACCOUNT)

    assert ref.id == "t1"
    assert seen[0]["siteUrl"] == "trial.webex.com"
    assert (seen[0]["enableAutomaticLock"], seen[0]["automaticLockMinutes"]) == (True, 0)
    assert seen[0]["unlockedMeetingJoinSecurity"] == "allowJoin"


def test_an_appointment_and_a_trial_call_on_the_groups_host_name_no_site_and_no_lock() -> None:
    from app.adapters.webex_meetings import meeting_body

    for request in (REQUEST, replace(REQUEST, join_before_host=True)):
        body = meeting_body(request, NOW)
        assert body.keys().isdisjoint({"siteUrl", "enableAutomaticLock", "automaticLockMinutes"})


@pytest.mark.parametrize(
    ("stored", "reason"),
    [
        ({"enableAutomaticLock": False}, "enableAutomaticLock=false"),
        ({"automaticLockMinutes": 10}, "automaticLockMinutes=10"),
        ({"siteUrl": "other.webex.com"}, "siteUrl=other.webex.com"),
    ],
)
async def test_a_trial_call_a_second_guest_could_enter_is_deleted_and_never_given_out(
    stored: dict[str, Any], reason: str
) -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "DELETE":
            return httpx.Response(204)
        return httpx.Response(200, json={"id": "t1", "webLink": "https://w/t1", **stored})

    with pytest.raises(IntegrationError, match="trial_not_isolated") as error:
        await _meetings(handler).create_meeting(ON_TRIAL_ACCOUNT)

    assert error.value.reason == reason
    assert error.value.retryable is False
    assert [method for method, _ in calls] == ["POST", "DELETE"]


async def test_a_refusal_keeps_its_cause_when_the_clean_up_fails_too() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            return httpx.Response(403)
        return httpx.Response(
            200, json={"id": "t1", "webLink": "https://w/t1", "enableAutomaticLock": False}
        )

    with pytest.raises(IntegrationError, match="trial_not_isolated"):
        await _meetings(handler).create_meeting(ON_TRIAL_ACCOUNT)


async def test_a_site_name_has_no_case_and_a_silent_answer_is_told_apart() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"id": "t1", "webLink": "https://w/t1", "siteUrl": "Trial.Webex.com"}
        )

    probe = await _meetings(handler).probe_meeting(ON_TRIAL_ACCOUNT)

    assert probe.unguarded == {}
    assert probe.unconfirmed == ("enableAutomaticLock", "automaticLockMinutes")
