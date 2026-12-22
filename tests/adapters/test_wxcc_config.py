"""``wxcc-config-check``: does WxCC's configuration route each group's work items?

Shapes recorded from the product owner's organisation on 2026-10-25 (eu2): one Work Item
channel, an asset with its own schema, an entry point whose flow queues every contact to one
queue. Names are kept, ids replaced.
"""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest

from app.adapters.diagnostics import CheckResult, format_report, passed
from app.adapters.wxcc_config import (
    PAGE_SIZE,
    PROJECT_ID,
    Asset,
    Channel,
    EntryPoint,
    GroupRouting,
    Queue,
    WxccConfig,
    bearer,
    check_groups,
    fetch_config,
    find_region,
    names_match,
    parse_flow,
    read_listing,
)
from tests.support.wxcc_config import FLOW_DOC, OPENPLANNER_SCHEMA, recorded_config

ORG = "11111111-2222-3333-4444-555555555555"


GROUP = GroupRouting("balie", "videoafspraak-prototype", "videoafspraak@example.video", "balie")


def _by_name(results: list[CheckResult]) -> dict[str, CheckResult]:
    return {r.name.split("] ", 1)[1]: r for r in results}


def test_the_recorded_prototype_asset_schema_is_refused() -> None:
    recorded = {"videoafspraak_Naam": (True, True), "videoafspraak_MeetingURL": (True, True)}

    results = _by_name(check_groups([GROUP], recorded_config(schema=recorded)))

    schema = results["asset schema"]
    assert not schema.ok
    assert schema.required
    assert "missing bookingReference" in schema.hint
    assert "requires videoafspraak_MeetingURL, videoafspraak_Naam" in schema.hint


def test_a_matching_setup_passes_and_names_the_queue() -> None:
    results = check_groups([GROUP], recorded_config())

    by_name = _by_name(results)
    assert by_name["channel"].ok
    assert by_name["asset"].ok
    assert by_name["asset schema"].ok
    assert by_name["entry point"].ok
    assert "videoafspraak_prototype" in by_name["flow queues"].hint
    assert passed(results)  # flow and naming findings only warn for a single group


def test_a_flow_without_the_routing_variable_fails_once_groups_share_the_asset() -> None:
    other = GroupRouting("paspoort", GROUP.channel, GROUP.business_address, "paspoort")

    results = check_groups([GROUP, other], recorded_config())

    routing = _by_name(results[: len(results) // 2])["flow routing"]
    assert not routing.ok
    assert routing.required
    assert "balie, paspoort" in routing.hint
    assert not passed(results)


def test_a_routing_flow_needs_a_branch_per_value() -> None:
    doc = {
        **FLOW_DOC,
        "variables": [{"name": "openplannerGroup", "type": "STRING"}],
        "nodes": [
            *FLOW_DOC["nodes"],
            {"name": "Case", "properties": {"activityName": "case", "cases": ["paspoort"]}},
        ],
    }

    results = _by_name(check_groups([GROUP], recorded_config(flow=parse_flow(doc))))

    assert results["flow routing"].ok
    branch = results["flow branch"]
    assert not branch.ok
    assert not branch.required
    assert "balie" in branch.hint


def test_missing_channel_asset_and_entry_point_are_failures() -> None:
    wrong = GroupRouting("balie", "openplanner-video", "openplanner@example.nl", "balie")

    results = _by_name(check_groups([wrong], recorded_config()))

    assert not results["channel"].ok
    assert "videoafspraak-prototype" in results["channel"].hint  # what exists instead
    assert not results["asset"].ok
    assert "videoafspraak@example.video" in results["asset"].hint


def test_an_asset_on_another_channel_fails() -> None:
    config = recorded_config()
    moved = WxccConfig(
        channels=(*config.channels, Channel("ch-2", "andere", "WORK_ITEM")),
        assets=(Asset("as-1", "x", "ch-2", "videoafspraak@example.video", OPENPLANNER_SCHEMA),),
        entry_points=config.entry_points,
        queues=config.queues,
        flows=config.flows,
    )

    asset = _by_name(check_groups([GROUP], moved))["asset"]

    assert not asset.ok
    assert "on channel andere" in asset.hint


def test_of_two_assets_with_the_address_the_one_on_the_groups_channel_is_taken() -> None:
    """The asset on another channel is listed first; the group's own, and its entry point, count."""
    config = recorded_config()
    elsewhere = Asset("as-x", "x", "ch-2", "videoafspraak@example.video", OPENPLANNER_SCHEMA)
    shared = replace(
        config,
        channels=(*config.channels, Channel("ch-2", "andere", "WORK_ITEM")),
        assets=(elsewhere, *config.assets),
    )

    results = _by_name(check_groups([GROUP], shared))

    assert results["asset"].ok, results["asset"].hint
    assert results["entry point"].ok, results["entry point"].hint


def test_an_inactive_entry_point_listed_first_does_not_hide_the_assets_active_one() -> None:
    config = recorded_config()
    active = config.entry_points[0]
    old = EntryPoint("ep-old", "old", active.asset_id, active.flow_id, False)

    results = _by_name(
        check_groups([GROUP], replace(config, entry_points=(old, *config.entry_points)))
    )

    assert results["entry point"].ok, results["entry point"].hint


def test_groups_with_one_address_on_two_channels_do_not_share_a_queue() -> None:
    """Another channel is another asset: the flow need not tell the two groups apart."""
    other = GroupRouting("paspoort", "andere", GROUP.business_address, "paspoort")

    results = check_groups([GROUP, other], recorded_config())

    own = {r.name.split("] ", 1)[1]: r for r in results if r.name.startswith("[balie]")}
    # Alone on its asset the routing variable is advice, not a requirement (see the shared case).
    assert not own["flow routing"].required, own["flow routing"].hint


def test_queue_naming_rule_matches_name_parts() -> None:
    assert names_match("balie", "ORG_videoafspraak_balie_01")
    assert names_match("video-afspraak", "Video_Afspraak")
    assert not names_match("balie", "balies_video")
    assert not names_match("", "anything")


def test_naming_rule_warns_when_several_queues_and_none_named_after_the_group() -> None:
    queues = (
        Queue("q-1", "videoafspraak_prototype", "WORK_ITEM"),
        Queue("q-2", "videoafspraak_paspoort", "WORK_ITEM"),
    )
    doc = {
        **FLOW_DOC,
        "variables": [{"name": "openplannerGroup", "type": "STRING"}],
        "nodes": [
            *FLOW_DOC["nodes"],
            {"name": "Q2", "properties": {"activityName": "queue-contact", "destination": "q-2"}},
            {"name": "Case", "properties": {"activityName": "case", "cases": ["balie"]}},
        ],
    }

    naming = _by_name(check_groups([GROUP], recorded_config(flow=parse_flow(doc), queues=queues)))[
        "queue naming"
    ]

    assert not naming.ok
    assert not naming.required
    assert "contains the routing value" in naming.hint


def test_screen_pop_and_non_work_item_queues_are_reported() -> None:
    queues = (Queue("q-1", "videoafspraak_prototype", "CHAT"),)

    results = _by_name(check_groups([GROUP], recorded_config(queues=queues)))

    assert not results["flow queues"].ok
    assert "CHAT" in results["flow queues"].hint
    assert not results["screen pop"].ok
    assert not results["screen pop"].required


def test_flow_summary_reads_variables_screen_pops_and_strings_only() -> None:
    summary = parse_flow(
        {**FLOW_DOC, "variables": [{"name": "openplannerGroup", "value": "secret-ish default"}]}
    )

    assert summary.variables == frozenset({"openplannerGroup"})
    assert summary.screen_pop_targets == frozenset()
    assert "q-1" in summary.strings


def _routes(handlers: dict[str, Callable[[httpx.Request], httpx.Response]]) -> httpx.AsyncClient:
    def route(request: httpx.Request) -> httpx.Response:
        for prefix, handler in handlers.items():
            if request.url.host + request.url.path == prefix or (
                request.url.host + request.url.path
            ).startswith(prefix):
                return handler(request)
        return httpx.Response(404, json={"error": {"reason": "nothing here"}})

    return httpx.AsyncClient(transport=httpx.MockTransport(route))


def _unknown_org(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        404, json={"error": {"reason": f"No Organization was found with id {ORG}"}}
    )


async def test_the_region_that_knows_the_organisation_is_found() -> None:
    http = _routes(
        {
            "api.wxcc-eu1.cisco.com/organization/": _unknown_org,
            "api.wxcc-eu2.cisco.com/organization/": lambda r: httpx.Response(
                200, json={"data": []}
            ),
        }
    )

    found = await find_region(bearer(http, "token"), "https://api.wxcc-eu1.cisco.com", ORG)

    assert found == "https://api.wxcc-eu2.cisco.com"


async def test_the_configured_region_is_kept_when_it_knows_the_organisation() -> None:
    http = _routes(
        {"api.wxcc-eu2.cisco.com/organization/": lambda r: httpx.Response(200, json={"data": []})}
    )

    found = await find_region(bearer(http, "token"), "https://api.wxcc-eu2.cisco.com", ORG)

    assert found == "https://api.wxcc-eu2.cisco.com"


async def test_config_is_fetched_with_selected_fields_and_no_secrets() -> None:
    seen: list[httpx.Request] = []
    base = f"api.wxcc-eu2.cisco.com/organization/{ORG}"

    def page(items: list[dict[str, Any]]) -> Callable[[httpx.Request], httpx.Response]:
        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={"data": items, "meta": {"totalPages": 1}})

        return handler

    asset = {
        "id": "as-1",
        "name": "videoafspraak-prototype",
        "channelId": "ch-1",
        "businessAddress": "videoafspraak@example.video",
        "dataSchema": [{"fieldKey": "bookingReference", "isRequired": True, "isViewable": True}],
        "webhookConfig": {"webhookUrl": "https://x", "webhookSecret": "never-kept"},
    }
    http = _routes(
        {
            f"{base}/v2/channel": page(
                [{"id": "ch-1", "name": "videoafspraak-prototype", "channelType": "WORK_ITEM"}]
            ),
            f"{base}/v2/asset": page([asset]),
            f"{base}/v2/entry-point": page(
                [
                    {
                        "id": "ep-1",
                        "name": "videoafspraak_prototype",
                        "channelType": "WORK_ITEM",
                        "channelAssetId": "as-1",
                        "flowId": "fl-1",
                        "active": True,
                    },
                    {"id": "ep-2", "name": "chat", "channelType": "CHAT"},
                ]
            ),
            f"{base}/v2/contact-service-queue": page(
                [{"id": "q-1", "name": "videoafspraak_prototype", "channelType": "WORK_ITEM"}]
            ),
            f"api.wxcc-eu2.cisco.com/{ORG}/project/{PROJECT_ID}/v2/flows/fl-1:export": (
                lambda r: httpx.Response(200, json=FLOW_DOC)
            ),
        }
    )

    config = await fetch_config(http, "token", "https://api.wxcc-eu2.cisco.com", ORG)

    assert [e.name for e in config.entry_points] == ["videoafspraak_prototype"]
    assert config.assets[0].fields == {"bookingReference": (True, True)}
    assert "never-kept" not in repr(config)
    assert config.flows["fl-1"] is not None
    queue_request = next(r for r in seen if r.url.path.endswith("contact-service-queue"))
    assert queue_request.url.params["attributes"] == "id,name,channelType"  # no agent data


def test_report_lines_carry_the_group() -> None:
    report = format_report(check_groups([GROUP], recorded_config()))

    assert "[balie] channel" in report


def test_the_probe_branch_is_advice_until_the_flow_ends_probes_itself() -> None:
    without = _by_name(check_groups([GROUP], recorded_config()))
    with_branch = parse_flow(
        {
            **FLOW_DOC,
            "nodes": [
                *FLOW_DOC["nodes"],
                {"name": "Case", "properties": {"activityName": "case", "value": "probe"}},
            ],
        }
    )

    assert not without["probe branch"].ok
    assert not without["probe branch"].required  # ADR 0082: OpenPlanner ends the probe itself
    assert without["probe branch"].code == "probe.missing"
    assert _by_name(check_groups([GROUP], recorded_config(flow=with_branch)))["probe branch"].ok


def test_a_screen_pop_in_an_event_flow_and_a_queue_by_name_are_found() -> None:
    # The API export keeps a Screen Pop on AgentAccepted under eventFlows (recorded 2026-11-02);
    # a flow imported from FlowV2 may name its queue instead of giving its id.
    doc = {
        **FLOW_DOC,
        "nodes": [
            {"name": "Q", "properties": {"activityName": "queue-contact", "queueId": "teams"}}
        ],
        "eventFlows": {
            "nodes": [{"name": "Pop", "properties": {"activityName": "screen-pop"}}],
            "edges": [],
        },
    }
    queues = (Queue("q-9", "teams", "WORK_ITEM"),)

    results = _by_name(check_groups([GROUP], recorded_config(flow=parse_flow(doc), queues=queues)))

    assert results["screen pop"].ok
    assert results["flow queues"].ok


def _pop(target: str | None) -> dict[str, Any]:
    properties = {"activityName": "screen-pop", "screenPopUrl": "{{meetingLink}}"}
    return {"name": "Pop", "properties": properties | ({"target": target} if target else {})}


@pytest.mark.parametrize("target", ["existingBrowserTab", "insideDesktop", None])
def test_a_screen_pop_that_does_not_open_a_new_browser_tab_is_a_warning(
    target: str | None,
) -> None:
    # In the desktop's own tab the meeting link leaves the agent desktop ("Leave site?").
    doc = {**FLOW_DOC, "eventFlows": {"nodes": [_pop(target)], "edges": []}}

    results = _by_name(check_groups([GROUP], recorded_config(flow=parse_flow(doc))))

    assert results["screen pop"].ok
    assert not results["screen pop tab"].ok
    assert not results["screen pop tab"].required
    assert results["screen pop tab"].code == "screenpop.same_tab"


DESIGNER_SCREEN_POP = {
    "activityId": "5f129c2178f95a6d46348a50",
    "activityName": "screen-pop",
    "activityType": "core",
    "activityVersionNumber": 60,
    "flowDecryptAccess": False,
    "name": "ScreenPopMeeting",
    "queryParameters": {},
    "screenPopDesktopLabel": "Videogesprek",
    "screenPopUrl": "{{NewContact.MediaPayload.message.workItemData.meetingLink}}",
    "target": "newBrowserTab",
}
"""A Screen Pop as Flow Designer exports it (shape and values of an export recorded 2026-12-22,
ids made neutral): the activity under ``process.activities`` and again as a diagram widget."""


def test_a_flow_designer_export_with_a_new_tab_screen_pop_passes() -> None:
    pop = "00000000-0000-4000-8000-00000000a001"
    doc = {
        **FLOW_DOC,
        "process": {"activities": {pop: {"id": pop, "properties": DESIGNER_SCREEN_POP}}},
        "diagram": {"widgets": {pop: {"id": pop, "properties": DESIGNER_SCREEN_POP}}},
    }

    results = _by_name(check_groups([GROUP], recorded_config(flow=parse_flow(doc))))

    assert parse_flow(doc).screen_pop_targets == frozenset({"newBrowserTab"})
    assert results["screen pop"].ok
    assert results["screen pop tab"].ok


def test_only_the_screen_pop_activity_counts_as_a_screen_pop() -> None:
    other = {"name": "Consent", "properties": {"activityName": "screen-recording-consent"}}
    doc = {**FLOW_DOC, "eventFlows": {"nodes": [_pop("newBrowserTab"), other], "edges": []}}

    results = _by_name(check_groups([GROUP], recorded_config(flow=parse_flow(doc))))

    assert results["screen pop tab"].ok


def test_a_screen_pop_in_a_new_browser_tab_passes() -> None:
    doc = {**FLOW_DOC, "eventFlows": {"nodes": [_pop("newBrowserTab")], "edges": []}}

    results = _by_name(check_groups([GROUP], recorded_config(flow=parse_flow(doc))))

    assert results["screen pop tab"].ok
    assert results["screen pop tab"].code == "screenpop.new_tab"


@pytest.mark.parametrize(
    ("body", "items"),
    [
        ({"data": [{"id": "a"}]}, [{"id": "a"}]),  # no meta: one page, as before
        ({"meta": {"totalPages": 1}}, []),  # no data: an empty listing
        ({"data": None, "meta": {"totalPages": 3}}, []),
    ],
)
async def test_a_v2_answer_without_meta_or_data_is_read_as_one_page(
    body: dict[str, Any], items: list[dict[str, Any]]
) -> None:
    asked: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        return httpx.Response(200, json=body)

    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))

    assert await read_listing(bearer(http, "token"), "https://api.example/x") == (items, True)
    assert len(asked) == 1


@pytest.mark.parametrize(("size", "complete"), [(3, True), (PAGE_SIZE, False)])
async def test_a_plain_list_that_ignores_the_page_is_read_once(size: int, complete: bool) -> None:
    """A tenant's ``/site`` answers every page with its whole list, in any order.

    One as long as the page asked for may be cut off, so it is not taken as the whole listing.
    """
    whole = [{"id": str(number), "name": f"Site {number}"} for number in range(size)]
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.params["page"])
        return httpx.Response(200, json=whole if len(asked) == 1 else whole[::-1])

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        listing = await read_listing(bearer(http, "token"), "https://api.example/site")

    assert listing == (whole, complete)
    assert asked == ["0", "1"]
