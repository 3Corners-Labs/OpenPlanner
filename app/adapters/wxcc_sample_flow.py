"""``wxcc-sample-flow``: a Flow Designer flow that routes OpenPlanner's work items (importable).

The flow is written in the format Flow Designer's **Import** takes: the one its own export
screen writes (``process.activities`` and ``links`` plus ``diagram.widgets`` that place every
activity and link on the canvas; a file without the diagram imports as an empty canvas). The
shape follows a flow exported from the product owner's organisation on 2026-11-02 and Cisco's
published sample flows. It holds what the runbook asks of a flow (``docs/wxcc-sample-flow.md``):

    NewContact ─► Case kind ─ probe ──► End Flow                      (ADR 0082 probe)
                            └ default ─► Screen Pop meetingLink ─► Case openplannerGroup
    Case openplannerGroup ─ <value> ─► Queue Contact <queue> ─► End Flow
                          └ default ─► Queue Contact <fallback queue> ─► End Flow

A conversation (ADR 0123, a custom messaging task) queues at once, without the probe and the Screen
Pop (``kind=TaskKind.CONVERSATION``):

    NewContact ─► Case openplannerGroup ─ <value> ─► Queue Contact <queue> ─► End Flow

A conversation's flow reads ``openplannerGroup`` from the flow variable of that name, which
OpenPlanner sends in ``flowSettings``; a work item's flow reads it from the work item data.
A variable of a work item was seen to stay empty, its default (2026-12-21), so in a conversation's
flow for one group the default is that group's routing value. Another value still finds no branch.
``kind`` and ``meetingLink`` come from the work item data in the start node's media payload.
*Apply* imports this layout as OpenPlanner's flow (ADR 0132 step 3) through the Flow API, in that
API's own format (``as_api_document``), with End Flow on the default
branch so that a group without a branch reaches no other group's queue; ``wxcc-sample-flow``
prints it for an administrator who imports by hand.
Set Contact Priority for direct calls is left to the admin: no export holds that activity's
id. The flow carries routing values and queue names only, never participant data.

An expression that does not resolve (a Case's ``error``) goes the way of the default branch, so no
task is left standing. End Flow ends the flow, not the work item: whoever sent a probe ends it.
"""

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.adapters.wxcc import PROBE_KIND, ROUTING_KEY, SCREEN_POP_ACTIVITY, SCREEN_POP_NEW_TAB
from app.domain.contact_center import TaskKind

WORK_ITEM_DATA = "NewContact.MediaPayload.message.workItemData"
"""Where a flow reads the work item's data: the start node's media payload (Cisco's Work Item
guide, "Flow Support"); seen to resolve in an organisation on 2026-12-21."""
SCREEN_POP_LABEL = "Videogesprek"
"""Label of the Screen Pop on Agent Desktop: the display name of ``meetingLink`` (runbook)."""

START_EVENT = {
    "eventSourceId": "5eff0e2eb10162499bc9f932",
    "eventClassificationId": "5f10475cf021306e89e1692c",
    "eventSpecificationId": "5f2d02144332507e39cc8a7f",
    "eventSourceName": "WebexContactCenter",
    "eventClassificationName": "VoiceInteractions",
    "eventSpecificationName": "ContactStartWorkflow",
}
"""The ids of the start event; the same for every organisation (recorded export)."""
EVENTS = (
    ("GlobalErrorHandling", "OnGlobalError", "627c0663e98eca854178bba6", "icon-warning-bold_20"),
    (
        "AgentOfferContact",
        "AgentOffered",
        "637da544c02b556cf406d192",
        "icon-assign-privilege-bold_20",
    ),
    ("ContactEnded", "ContactEnded", "5f354a336fb8c44e97ccb30e", "icon-cancel-bold_20"),
    (
        "AgentContactAssigned",
        "AgentAccepted",
        "5f354a0c6fb8c44e97ccb30d",
        "icon-assign-host-bold_20",
    ),
)
"""Event handlers every flow carries: (name, display name, specification id, icon)."""

WORK_ITEM_CHANNEL = ("WORK_ITEM", "Work Item", "workItem")
CUSTOM_MESSAGING_CHANNEL = ("CUSTOM_MESSAGING", "Custom Messaging", "customMessaging")
"""A Queue Contact's channel type, its label, and the word ``associatedChannels`` uses. The
messaging words follow the work item's; no flow of that kind has been exported yet."""
CHANNELS = {TaskKind.FORM: WORK_ITEM_CHANNEL, TaskKind.CONVERSATION: CUSTOM_MESSAGING_CHANNEL}
"""The channel type of a flow's queues, by the task kind it is for."""

NODE_TYPES = {"start": "start", "end": "end", "event": "event"}
"""The Flow API's ``activityType`` of an activity's ``group``; every other group is an action."""

# Layout of the canvas: a column per step (pixels).
COLUMNS = (60, 330, 600, 900, 1170, 1470, 1740)
PORT_STEP = 33.4  # distance between the output ports of a Case
IN_OFFSET = (-9.2, 14.0)  # input port, from the widget's top-left corner
OUT_OFFSET = (165.2, 14.0)  # first output port


@dataclass(frozen=True)
class Route:
    """One Case branch: a routing value and the queue its work items go to."""

    value: str
    queue: str


def _id() -> str:
    """Return a new identifier."""
    return str(uuid.uuid4())


class _Flow:
    """Collects activities, links and their widgets while the flow is put together."""

    def __init__(self) -> None:
        self.activities: dict[str, dict[str, Any]] = {}
        self.links: list[dict[str, Any]] = []
        self.widgets: dict[str, dict[str, Any]] = {}
        self._ports: dict[str, dict[str, dict[str, Any]]] = {}
        self._by_name: dict[str, str] = {}

    def add(
        self,
        name: str,
        group: str,
        widget_type: str,
        properties: dict[str, Any],
        position: tuple[float, float],
        outputs: Sequence[str],
    ) -> None:
        """Add an activity and its widget; ``outputs`` are its output port names, top down."""
        aid = _id()
        props = {"name": name, "_renderRequestTimestamp": 0, **properties}
        self.activities[aid] = {"id": aid, "name": name, "group": group, "properties": props}
        self._by_name[name] = aid
        x, y = position
        ports: dict[str, dict[str, Any]] = {}
        if widget_type != "start":
            ports["in"] = self._port("in", True, x + IN_OFFSET[0], y + IN_OFFSET[1], "left")
        step = PORT_STEP if group == "enum-gateway" else 108.0
        top = 90.0 if widget_type == "start" else OUT_OFFSET[1]
        for i, port in enumerate(outputs):
            ports[port] = self._port(port, False, x + OUT_OFFSET[0], y + top + i * step, "right")
        self._ports[aid] = ports
        self.widgets[aid] = {
            "id": _id(),
            "type": widget_type,
            "widgetType": "activity",
            "label": "New Activity Widget in Diagram",
            "point": {"x": x, "y": y},
            "ports": list(ports.values()),
            "properties": props,
        }

    @staticmethod
    def _port(name: str, is_source: bool, x: float, y: float, side: str) -> dict[str, Any]:
        """Return a port as the canvas stores it (the input port is the 'source' one)."""
        return {
            "portId": _id(),
            "isSourcePort": is_source,
            "linkId": None,
            "type": "arrow",
            "links": [],
            "properties": {"x": x, "name": name, "y": y, "label": name, "alignment": side},
        }

    def link(self, source: str, port: str, target: str) -> None:
        """Connect output ``port`` of activity ``source`` to the input of ``target``."""
        sid, tid = self._by_name[source], self._by_name[target]
        lid, wid = _id(), _id()
        src, dst = self._ports[sid][port], self._ports[tid]["in"]
        self.links.append(
            {
                "id": lid,
                "sourceActivityId": sid,
                "targetActivityId": tid,
                "conditionExpr": port,
                "properties": {"value": port},
            }
        )
        for end in (src, dst):
            end["linkId"] = wid
            end["links"].append(wid)
        start = {"x": src["properties"]["x"] + 10, "y": src["properties"]["y"] + 10}
        stop = {"x": dst["properties"]["x"] + 10, "y": dst["properties"]["y"] + 10}
        colour = "var(--mds-color-theme-outline-theme-normal)"
        self.widgets[lid] = {
            "id": wid,
            "type": "arrow",
            "widgetType": "link",
            "label": "[object Object]",
            "properties": {
                "curvyness": 50,
                "selected": False,
                "color": colour,
                "points": [
                    {"id": _id(), "type": "point", **start},
                    {"id": _id(), "type": "point", **stop},
                ],
                "width": 2,
                "selectedColor": colour,
            },
            "points": [],
            "sourcePort": {
                "id": src["portId"],
                "activeWidgetId": self.widgets[sid]["id"],
                "point": {"x": round(start["x"]), "y": round(start["y"])},
            },
            "targetPort": {
                "id": dst["portId"],
                "activeWidgetId": self.widgets[tid]["id"],
                "point": {"x": round(stop["x"]), "y": round(stop["y"])},
            },
        }


def _case(expression: str, values: Sequence[str]) -> dict[str, Any]:
    """Return the properties of a Case with one numbered branch per value (ports ``0``, ``1``…)."""
    return {
        "activityId": "case-statement",
        "activityName": "case-statement",
        "activityVersionNumber": None,
        "expression": expression,
        "expression:radioName": "build-expression",
        "expression_radioName": "build-expression",
        "menuLinks": [str(i) for i in range(len(values))],
        "menuLinks_input": list(values),
        "menuLinks:input": list(values),
        "description": expression.strip("{}"),
    }


def _queue(
    queue: str, queue_ids: Mapping[str, str], channel: tuple[str, str, str]
) -> dict[str, Any]:
    """Return the properties of a Queue Contact on ``queue``, of the channel type ``channel``."""
    kind, label, _ = channel
    return {
        "activityId": "604b5eedf36fe105fe8dae31",
        "activityName": "queue-contact",
        "activityVersionNumber": 339,
        "activityType": "core",
        "channelType": kind,
        "channelType:name": label,
        "channelType_name": label,
        "channelType:type": None,
        "channelType_type": None,
        "queueRadioGroup": "staticQueue",
        "destination": queue_ids.get(queue),
        "destination:name": queue,
        "destination_name": queue,
        "destination:type": None,
        "destination_type": None,
        "destinationVariable": None,
        "fallbackQueue": None,
        "fallbackQueue:name": None,
        "fallbackQueue_name": None,
        "skills": None,
        "toggle": False,
        "toggleAgentAvailability": False,
        "agentAvailabilityRadioGroup": None,
        "agentAvailabilityVariable": None,
        "priority": None,
        "priority:name": None,
        "priority_name": None,
        "priorityRadioGroup": None,
        "priorityVariable": None,
        "flowDecryptAccess": False,
    }


def _end() -> dict[str, Any]:
    """Return the properties of End Flow."""
    return {
        "activityId": "end",
        "activityName": "end",
        "activityVersionNumber": None,
        "activityType": "logic",
    }


def _event_flows() -> dict[str, Any]:
    """Return the global event handlers, empty, as Flow Designer creates them."""
    activities: dict[str, Any] = {}
    widgets: dict[str, Any] = {}
    on_events: dict[str, str] = {}
    for i, (name, display, spec, icon) in enumerate(EVENTS):
        aid = _id()
        props = {
            "eventSourceId": START_EVENT["eventSourceId"],
            "eventSourceName": "WebexContactCenter",
            "displayName": display,
            "iconDiagram": icon,
            "activityName": "Event",
            "activityId": "event",
            "eventSpecificationId": spec,
            "activityVersionNumber": None,
            "eventSpecificationName": name,
            "name": name,
            "eventClassificationId": START_EVENT["eventClassificationId"],
            "eventClassificationName": "VoiceInteractions",
            "event": display,
            "_renderRequestTimestamp": 0,
            "activityType": "logic",
        }
        activities[aid] = {"id": aid, "name": name, "group": "event", "properties": props}
        on_events[name] = aid
        y = 115 + 115 * i
        out = {"x": 265.2, "name": "out", "y": y + 14, "label": "out", "alignment": "right"}
        widgets[aid] = {
            "id": _id(),
            "type": "event",
            "widgetType": "activity",
            "label": "New Activity Widget in Diagram",
            "point": {"x": 100, "y": y},
            "ports": [
                {
                    "portId": _id(),
                    "isSourcePort": False,
                    "linkId": None,
                    "type": "arrow",
                    "links": [],
                    "properties": out,
                }
            ],
            "properties": props,
        }
    return {
        "eventsMap": {
            "GLOBAL_EVENTS": {
                "id": "GLOBAL_EVENTS",
                "name": "name",
                "description": "description",
                "process": {"activities": activities, "links": []},
                "onEvents": on_events,
                "diagram": {"widgets": widgets, "properties": {}},
            }
        },
        "properties": {"offsetX": 0, "offsetY": 0, "zoom": 0, "gridSize": 20},
    }


def sample_flow(
    name: str,
    routes: Sequence[Route],
    fallback_queue: str | None,
    queue_ids: Mapping[str, str] | None = None,
    channels: Sequence[tuple[str, str]] = (),
    kind: TaskKind = TaskKind.FORM,
    description: str = "OpenPlanner work items: probe, Screen Pop, queue per group",
) -> dict[str, Any]:
    """Return the sample flow for ``routes``, with ``fallback_queue`` on the default branch.

    Args:
        name: Flow name in Flow Designer (unique in the organisation).
        routes: One Case branch per routing value, in order; values must be unique.
        fallback_queue: Queue of the default branch (a routing value without a branch);
            ``None`` ends the flow there, so such a task reaches no other group's queue.
        queue_ids: Id of each queue by name, from the organisation's configuration; a queue
            without an id is still shown by name and chosen again in Flow Designer.
        channels: Id and name of each channel that starts the flow; the flow must name them,
            or Flow Designer refuses its queues ("the channel type does not match what triggers
            the flow").
        kind: The task kind the flow is for: a conversation (ADR 0123) has no probe and no
            Screen Pop, and queues of the custom messaging type.
        description: The flow's description; *Apply* writes its version in it (ADR 0132).

    Raises:
        ValueError: when a routing value occurs twice.
    """
    values = [route.value for route in routes]
    if len(set(values)) != len(values):
        raise ValueError("duplicate routing value")
    ids = queue_ids or {}
    channel = CHANNELS[kind]
    source = f"{WORK_ITEM_DATA}.{ROUTING_KEY}" if kind is TaskKind.FORM else ROUTING_KEY
    flow = _Flow()
    n = len(routes)
    flow.add(
        "NewContact",
        "start",
        "start",
        {
            "activityId": "start",
            "activityName": "NewContact",
            "activityVersionNumber": None,
            "activityType": "logic",
            "event": "NewContact",
            "flowType": START_EVENT,
        },
        (COLUMNS[0], 40),
        ["out"],
    )
    if kind is TaskKind.FORM:
        _probe_and_screen_pop(flow)
    flow.add(
        "CaseGroup",
        "enum-gateway",
        "enum-gateway",
        _case(f"{{{{{source}}}}}", values),
        (COLUMNS[4], 40),
        [*(str(i) for i in range(n)), "error", "default"],
    )
    for i, route in enumerate(routes):
        flow.add(
            f"Queue_{i}",
            "action",
            "action",
            _queue(route.queue, ids, channel),
            (COLUMNS[5], 40 + 140 * i),
            ["default", "failure"],
        )
    if fallback_queue is not None:
        flow.add(
            "QueueDefault",
            "action",
            "action",
            _queue(fallback_queue, ids, channel),
            (COLUMNS[5], 40 + 140 * n),
            ["default", "failure"],
        )
    flow.add("EndFlow", "end", "end", _end(), (COLUMNS[6], 40 + 70 * n), [])
    if kind is TaskKind.CONVERSATION:
        flow.link("NewContact", "out", "CaseGroup")
    else:
        flow.link("NewContact", "out", "CaseKind")
        flow.link("CaseKind", "0", "EndProbe")
        flow.link("CaseKind", "default", "ScreenPopMeeting")
        flow.link("CaseKind", "error", "ScreenPopMeeting")
        flow.link("ScreenPopMeeting", "default", "CaseGroup")
    for i in range(n):
        flow.link("CaseGroup", str(i), f"Queue_{i}")
        flow.link(f"Queue_{i}", "default", "EndFlow")
    if fallback_queue is None:
        flow.link("CaseGroup", "default", "EndFlow")
        flow.link("CaseGroup", "error", "EndFlow")
    else:
        flow.link("CaseGroup", "default", "QueueDefault")
        flow.link("CaseGroup", "error", "QueueDefault")
        flow.link("QueueDefault", "default", "EndFlow")
    alone = kind is TaskKind.CONVERSATION and n == 1
    return _document(
        name,
        description,
        flow,
        [(*pair, channel[2]) for pair in channels],
        values[0] if alone else "",
    )


def as_api_document(designer: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``sample_flow``'s document in the format the Flow API imports (FlowV2).

    The API's ``v2/flows:import`` refuses the file Flow Designer's own **Import** takes, and
    Flow Designer shows an API document as an empty canvas; so the layout has one home and the
    API's form is made from it. Cisco's Flow API reference: ``nodes`` with an ``activityType``,
    ``edges`` that name their nodes, one ``eventFlows`` process, no diagram.
    """
    nodes, edges = _graph(designer["process"])
    handlers, handler_edges = _graph(
        designer["eventFlows"]["eventsMap"]["GLOBAL_EVENTS"]["process"]
    )
    return {
        "name": designer["name"],
        "flowType": designer["flowType"],
        "description": designer["description"],
        "associatedChannels": designer["associatedChannels"],
        "variables": designer["variables"],
        "nodes": nodes,
        "edges": edges,
        "eventFlows": {"nodes": handlers, "edges": handler_edges},
        "preferences": [],
    }


def _graph(process: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return one process's activities as the API's nodes, and its links as edges by name."""
    activities = process["activities"]
    nodes = [
        {
            "id": activity["id"],
            "name": activity["name"],
            "activityType": NODE_TYPES.get(activity["group"], "action"),
            "properties": activity["properties"],
        }
        for activity in activities.values()
    ]
    edges = [
        {
            "id": link["id"],
            "from": activities[link["sourceActivityId"]]["name"],
            "to": activities[link["targetActivityId"]]["name"],
            "condition": link["conditionExpr"],
            "properties": link["properties"],
        }
        for link in process["links"]
    ]
    return nodes, edges


def _probe_and_screen_pop(flow: _Flow) -> None:
    """Add a work item's first steps: the probe's own end (ADR 0082) and the Screen Pop."""
    flow.add(
        "CaseKind",
        "enum-gateway",
        "enum-gateway",
        _case(f"{{{{{WORK_ITEM_DATA}.kind}}}}", [PROBE_KIND]),
        (COLUMNS[1], 40),
        ["0", "error", "default"],
    )
    flow.add("EndProbe", "end", "end", _end(), (COLUMNS[2], 0), [])
    flow.add(
        "ScreenPopMeeting",
        "action",
        "action",
        {
            "activityId": "5f129c2178f95a6d46348a50",
            "activityName": SCREEN_POP_ACTIVITY,
            "activityVersionNumber": 60,
            "activityType": "core",
            "screenPopUrl": f"{{{{{WORK_ITEM_DATA}.meetingLink}}}}",
            "screenPopDesktopLabel": SCREEN_POP_LABEL,
            "target": SCREEN_POP_NEW_TAB,
            "queryParameters": {},
            "flowDecryptAccess": False,
        },
        (COLUMNS[3], 240),
        ["default"],
    )


def _document(
    name: str,
    description: str,
    flow: _Flow,
    channels: Sequence[tuple[str, str, str]],
    routing_default: str,
) -> dict[str, Any]:
    """Return the flow document around ``flow``'s activities: variables, events, channels.

    ``routing_default`` is what the routing variable holds when a task brings no value for it.
    """
    return {
        "version": 1,
        "flowType": "FLOW",
        "name": re.sub(r"\W", "_", name),
        "description": description,
        "comment": "",
        "variables": [
            {
                "name": ROUTING_KEY,
                "description": "Routing value of the OpenPlanner group (flowSettings)",
                "type": "STRING",
                "value": routing_default,
                "isCAD": False,
                "desktopLabel": "",
                "isAgentEditable": False,
                "source": "",
                "isReportable": True,
                "overwrite": False,
                "isSecure": False,
                "id": "",
                "isExternalized": True,
                "resourceType": "",
            }
        ],
        "process": {"activities": flow.activities, "links": flow.links},
        "diagram": {
            "widgets": flow.widgets,
            "properties": {"offsetX": 0, "offsetY": 100, "zoom": 70, "gridSize": 20},
        },
        "eventFlows": _event_flows(),
        "runtimeVariables": [],
        "validating": True,
        "persist": True,
        "validationResults": [],
        "variableOrders": {"pop-over": [], "interaction-panel": []},
        "settings": [
            {
                "name": "showActivityWait",
                "value": "false",
                "type": "BOOLEAN",
                "group": "activityWait",
            },
            {"name": "audioFile", "value": "", "type": "STRING", "group": "activityWait"},
            {"name": "delayTime", "value": "2000", "type": "INTEGER", "group": "activityWait"},
        ],
        "associatedChannels": [
            {"channelType": word, "id": ident, "name": label} for ident, label, word in channels
        ],
        "flowOutcome": None,
    }
