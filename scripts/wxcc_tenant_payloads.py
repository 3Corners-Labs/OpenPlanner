"""What the WxCC configuration API is sent for each object of a tenant description.

One function per kind turns an object of ``scripts/wxcc_tenant.py`` into the body of its create
call, with the field names of Cisco's API reference (read 2026-12-17; ``docs/wxcc-tenant.md``).
Nothing here calls the platform: ``scripts/wxcc_tenant_apply.py`` sends what these return.

The values a description does not hold (a queue's service level, a channel's icon) are the
constants below. They are a test environment's values, not settings of the product: change them
in Control Hub after the build, or here.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from app.adapters.wxcc import REQUIRED_FIELDS, WORK_ITEM_FIELDS
from scripts.wxcc_tenant import (
    Asset,
    Channel,
    EntryPoint,
    MultimediaProfile,
    Queue,
    Skill,
    SkillProfile,
    Team,
    Tenant,
)

WEBHOOK_URL_ENV = "WXCC_TENANT_WEBHOOK_URL"
"""Where a messaging asset delivers its messages: the address of *Chat messages* in the portal."""
WEBHOOK_SECRET_ENV = "WXCC_TENANT_WEBHOOK_SECRET"  # noqa: S105 - the variable's name
"""The secret of that address; read from the environment, never from a description."""

CHANNEL_TYPES = {
    "work_item": "WORK_ITEM",
    "custom_messaging": "CUSTOM_MESSAGING",
    "telephony": "TELEPHONY",
    "chat": "CHAT",
    "email": "EMAIL",
    "social": "SOCIAL_CHANNEL",
}
"""The API's word for each channel type of the syntax."""
SKILL_TYPES = {"boolean": "Boolean", "proficiency": "Proficiency", "text": "Text", "enum": "enum"}
"""The API's word for each skill type of the syntax."""
DISPLAY_NAMES = {
    "bookingReference": "Afspraak",
    "firstName": "Voornaam",
    "startTime": "Starttijd",
    "groupName": "Team",
    "meetingLink": "Videogesprek",
    "kind": "Soort (scheduled/direct/cancelled/probe)",
}
"""What the agent reads next to each field of a work item: the schema table of the runbook."""
SERVICE_LEVEL_SECONDS = 60
MAX_ACTIVE_CONTACTS = 50
MAX_SECONDS_IN_QUEUE = 3600
CHANNEL_ICONS = {"work_item": "video-regular", "custom_messaging": "chat-regular"}
"""The Momentum icon of a custom channel; the API asks for one."""
MAX_MESSAGE_CHARACTERS = 5000

Ids = Callable[[str, str], str]
"""Returns the platform's id of the object of a kind with a name; raises ``Blocked`` without."""


class Blocked(Exception):  # noqa: N818 - a step that waits, not a fault
    """An object cannot be made yet: ``reason`` says what it waits for."""

    def __init__(self, reason: str) -> None:
        """Keep ``reason`` for the step's outcome."""
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Context:
    """What a payload needs besides its object: the description, the ids and the environment."""

    tenant: Tenant
    ids: Ids
    env: Mapping[str, str]


def _skill(item: Skill, _: Context) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": item.name,
        "serviceLevelThreshold": 0,
        "active": True,
        "skillType": SKILL_TYPES[item.type],
    }
    if item.values:
        body["enumSkillValues"] = [{"name": value} for value in item.values]
    return body


def _skill_profile(item: SkillProfile, context: Context) -> dict[str, Any]:
    types = {skill.name: skill.type for skill in context.tenant.skills}
    active: list[dict[str, Any]] = []
    for held in item.skills:
        kind = types[held.skill]
        if kind == "enum":
            raise Blocked("the value of an enum skill is set by hand in version 1")
        entry: dict[str, Any] = {"skillId": context.ids("skills", held.skill)}
        # The API asks for booleanValue on every entry; the other types add their own value.
        entry["booleanValue"] = held.value if kind == "boolean" else True
        if kind == "proficiency":
            entry["proficiencyValue"] = held.value
        if kind == "text":
            entry["textValue"] = held.value
        active.append(entry)
    return {"name": item.name, "activeSkills": active}


def _multimedia_profile(item: MultimediaProfile, _: Context) -> dict[str, Any]:
    return {
        "name": item.name,
        "active": True,
        "blendingModeEnabled": True,
        "blendingMode": "BLENDED",
        "telephony": item.telephony,
        "chat": item.chat,
        "email": item.email,
        "social": item.social,
        "workItem": item.work_item,
        "customMessaging": item.custom_messaging,
    }


def _team(item: Team, context: Context) -> dict[str, Any]:
    if not item.site:
        raise Blocked("a team needs a site: name one that exists in the tenant")
    body: dict[str, Any] = {
        "name": item.name,
        "teamType": "AGENT",
        "teamStatus": "IN_SERVICE",
        "active": True,
        "siteId": context.ids("sites", item.site),
        "rankQueuesForTeam": False,
    }
    for key, kind, name in (
        ("skillProfileId", "skill_profiles", item.skill_profile),
        ("multiMediaProfileId", "multimedia_profiles", item.multimedia_profile),
        ("desktopLayoutId", "desktop_layouts", item.desktop_layout),
    ):
        if name:
            body[key] = context.ids(kind, name)
    return body


def _queue(item: Queue, context: Context) -> dict[str, Any]:
    skills_based = item.routing == "skills_based"
    body: dict[str, Any] = {
        "name": item.name,
        "queueType": "INBOUND",
        "channelType": CHANNEL_TYPES[item.channel_type],
        "active": True,
        "checkAgentAvailability": False,
        "serviceLevelThreshold": SERVICE_LEVEL_SECONDS,
        "maxActiveContacts": MAX_ACTIVE_CONTACTS,
        "maxTimeInQueue": MAX_SECONDS_IN_QUEUE,
        "routingType": "SKILLS_BASED" if skills_based else "LONGEST_AVAILABLE_AGENT",
        "queueRoutingType": "TEAM_BASED",
        "callDistributionGroups": [
            {
                "agentGroups": [{"teamId": context.ids("teams", team)} for team in item.teams],
                "order": 1,
                "duration": 0,
            }
        ],
    }
    if skills_based:
        body["skillBasedRoutingType"] = "LONGEST_AVAILABLE_AGENT"
    return body


def _channel(item: Channel, _: Context) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": item.name,
        "channelType": CHANNEL_TYPES[item.type],
        "logoType": "MOMENTUM",
        "logoIconName": CHANNEL_ICONS.get(item.type, "chat-regular"),
    }
    if item.type == "custom_messaging":
        body["messagingPolicy"] = {
            "maxMessageCharacters": MAX_MESSAGE_CHARACTERS,
            "allowFileAttachments": False,
        }
    return body


def _asset(item: Asset, context: Context) -> dict[str, Any]:
    channel = next(c for c in context.tenant.channels if c.name == item.channel)
    body: dict[str, Any] = {
        "name": item.name,
        "channelType": CHANNEL_TYPES[channel.type],
        "channelId": context.ids("channels", item.channel),
        "businessAddress": item.business_address,
    }
    if item.data_schema:
        body["dataSchema"] = [
            {
                "fieldKey": key,
                "displayName": DISPLAY_NAMES[key],
                "isViewable": True,
                "isRequired": key in REQUIRED_FIELDS,
            }
            for key in WORK_ITEM_FIELDS
        ]
    if item.message_webhook:
        missing = [n for n in (WEBHOOK_URL_ENV, WEBHOOK_SECRET_ENV) if not context.env.get(n)]
        if missing:
            raise Blocked(f"set {' and '.join(missing)}: the address and secret of Chat messages")
        body["webhookConfig"] = {
            "webhookUrl": context.env[WEBHOOK_URL_ENV],
            "webhookSecret": context.env[WEBHOOK_SECRET_ENV],
        }
    return body


def _entry_point(item: EntryPoint, context: Context) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": item.name,
        "entryPointType": "INBOUND",
        "channelType": CHANNEL_TYPES[item.channel_type],
        "active": item.active,
        "serviceLevelThreshold": SERVICE_LEVEL_SECONDS,
        "maximumActiveContacts": MAX_ACTIVE_CONTACTS,
    }
    asset = next((a for a in context.tenant.assets if a.name == item.asset), None)
    if asset is not None:
        body["channelId"] = context.ids("channels", asset.channel)
        body["channelAssetId"] = context.ids("assets", asset.name)
    if item.flow:
        body["flowId"] = context.ids("flows", item.flow)
    return body


_PAYLOADS: dict[str, Callable[[Any, Context], dict[str, Any]]] = {
    "skills": _skill,
    "skill_profiles": _skill_profile,
    "multimedia_profiles": _multimedia_profile,
    "teams": _team,
    "queues": _queue,
    "channels": _channel,
    "assets": _asset,
    "entry_points": _entry_point,
}


def payload(kind: str, item: object, context: Context) -> dict[str, Any]:
    """Return the body of the call that makes ``item``, an object of ``kind``.

    Raises:
        Blocked: When the object waits for something: an object it refers to that does not
            exist yet, or a value of the environment that is not set.
    """
    return _PAYLOADS[kind](item, context)


def masked(body: Mapping[str, Any]) -> dict[str, Any]:
    """Return ``body`` as it may be shown: the webhook's address and secret left out."""
    shown = dict(body)
    if "webhookConfig" in shown:
        shown["webhookConfig"] = {"webhookUrl": "(set)", "webhookSecret": "(set)"}
    return shown
