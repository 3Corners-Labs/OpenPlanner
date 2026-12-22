"""The WxCC configuration API behind ``scripts/wxcc_tenant_apply.py``: a tenant in memory.

``FakeTenant`` answers the calls the executor makes (listing, creating, changing and deleting
configuration objects, and importing, exporting, publishing and deleting flows) the way Cisco's
API reference describes them, and records every write, so no test talks to Webex.
"""

import json
import re
import uuid
from typing import Any

import httpx

ORG = "0f0e0d0c-0000-4000-8000-000000000001"
"""The organisation the fake token belongs to."""
TOKEN = "fake-access-token-0123456789"
"""The one access token the fake tenant accepts."""
SKILL_TYPES = frozenset({"BOOLEAN", "PROFICIENCY", "TEXT", "ENUM"})
"""The skill types a tenant takes: upper case, as the lab tenant answered on 2026-12-18."""
DISPLAY_NAME = re.compile(r"[A-Za-z0-9_-]+( [A-Za-z0-9_-]+)*")
"""What a tenant takes as a field's display name, as the lab tenant answered on 2026-12-18."""
PAGED = frozenset({"channel", "asset", "entry-point", "contact-service-queue", "desktop-layout"})
"""Resources whose listing is the ``/v2`` shape: ``{"meta": ..., "data": [...]}``."""
_OBJECT = re.compile(
    r"^/organization/(?P<org>[^/]+)/(?:v2/)?(?P<resource>[a-z-]+)(?:/(?P<id>[^/]+))?$"
)
_FLOW = re.compile(
    r"^/(?P<org>[^/]+)/project/[^/]+/(?:v2/)?flows(?:/(?P<id>[^/:]+))?(?::(?P<verb>[a-z]+))?$"
)


class FakeTenant:
    """Stands in for one organisation's configuration and its flows.

    ``objects`` holds the configuration per resource (``skill``, ``team``, ...), ``flows`` the
    flow documents by id, ``writes`` every call that was not a GET as ``(method, path, body)``,
    ``calls`` how many calls arrived at all, ``requests`` every call as ``(method, path, body)``.
    ``refuse`` names writes that answer 400, as ``(method, resource)``; the answer repeats the
    request, as an API may. ``page_size`` caps a page of a listing, whatever was asked. ``host``,
    when set, is the one regional host that knows the organisation: every other host answers
    404 to anything but the subscriptions. ``unlisted`` names listings that do not exist, by the
    part of their path after the organisation's id (``/v2/user``); ``forbidden`` listings that
    answer 403 under either version, by resource (``team``); ``garbled`` listings that answer
    200 with something that is not a listing.

    For the group check's chain of a conversation (ADR 0123 step 7d) it also answers the Search
    API's sessions of a team (``sessions`` by team id, in the shape of ``agentSession``;
    ``search_status`` other than 200 refuses the search).
    """

    def __init__(self) -> None:
        self.objects: dict[str, list[dict[str, Any]]] = {}
        self.flows: dict[str, dict[str, Any]] = {}
        self.published: list[str] = []
        self.writes: list[tuple[str, str, Any]] = []
        self.calls = 0
        self.requests: list[tuple[str, str, Any]] = []
        self.refuse: set[tuple[str, str]] = set()
        self.page_size = 100
        self.host: str | None = None
        self.unlisted: set[str] = set()
        self.forbidden: set[str] = set()
        self.garbled: set[str] = set()
        self.sessions: dict[str, list[dict[str, Any]]] = {}
        self.search_status = 200

    def add(self, resource: str, **fields: Any) -> dict[str, Any]:
        """Put an object in the tenant, as if it was made earlier; return it with its id."""
        item = {"id": str(uuid.uuid4()), **fields}
        self.objects.setdefault(resource, []).append(item)
        return item

    def names(self, resource: str) -> list[str]:
        """Return the names of the objects of ``resource``."""
        return [str(item.get("name")) for item in self.objects.get(resource, [])]

    def named(self, resource: str, name: str) -> dict[str, Any]:
        """Return the object of ``resource`` called ``name``."""
        return next(item for item in self.objects[resource] if item.get("name") == name)

    def transport(self) -> httpx.MockTransport:
        """Return the transport an ``httpx.Client`` talks to this tenant through."""
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls += 1
        self.requests.append((request.method, path, _body(request)))
        if request.headers.get("Authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401)
        if path == "/v2/subscriptions":
            return httpx.Response(200, json={"meta": {"orgId": ORG}, "data": []})
        if self.host is not None and request.url.host != self.host:
            return httpx.Response(404)
        if path == "/search" and request.method == "POST":
            return self._search(_body(request))
        if request.method == "GET" and path.split(ORG, 1)[-1] in self.unlisted:
            return httpx.Response(404)
        body = _body(request)
        if request.method != "GET":
            self.writes.append((request.method, path, body))
        flow = _FLOW.match(path)
        found = flow or _OBJECT.match(path)
        if found is None or found["org"] != ORG:
            return httpx.Response(403)
        if flow is not None:
            return self._flow(request, flow["id"], flow["verb"], body)
        if request.method == "GET" and found["id"] is None:
            if found["resource"] in self.forbidden:
                return httpx.Response(403)
            if found["resource"] in self.garbled:
                return httpx.Response(200, text="<html>maintenance</html>")
        return self._object(request, found["resource"], found["id"], body)

    def _search(self, body: Any) -> httpx.Response:
        """Answer an ``agentSession`` query with the sessions of the team it filters on."""
        if self.search_status != 200:
            return httpx.Response(self.search_status, json={"errors": [{"message": "refused"}]})
        team = re.search(r'teamId: \{equals: "([^"]+)"\}', str(body.get("query", "")))
        sessions = self.sessions.get(team.group(1), []) if team else []
        return httpx.Response(200, json={"data": {"agentSession": {"agentSessions": sessions}}})

    def _object(
        self, request: httpx.Request, resource: str, ident: str | None, body: Any
    ) -> httpx.Response:
        items = self.objects.setdefault(resource, [])
        if (request.method, resource) in self.refuse:
            return httpx.Response(400, json={"error": {"message": "refused", "request": body}})
        if ident is None and request.method == "GET":
            start = int(request.url.params.get("page", "0")) * self.page_size
            page = items[start : start + self.page_size]
            if resource in PAGED:
                pages = -(-len(items) // self.page_size) or 1
                return httpx.Response(200, json={"meta": {"totalPages": pages}, "data": page})
            return httpx.Response(200, json=page)
        if ident is None and request.method == "POST":
            if resource == "skill" and body.get("skillType") not in SKILL_TYPES:
                return httpx.Response(400, json={"error": {"reason": "Bad payload: skillType"}})
            if resource == "contact-service-queue" and body.get("channelType") != "TELEPHONY":
                extra = sorted({"checkAgentAvailability", "maxActiveContacts"} & set(body))
                if extra:
                    reason = ", ".join(f"{name}: unsupported property." for name in extra)
                    return httpx.Response(400, json={"error": {"reason": f"[{reason}]"}})
            if body.get("channelType") == "CUSTOM_MESSAGING" and resource.endswith("queue"):
                if body.get("imiOrgType") not in ("MIXED_MODE", "IMI"):
                    reason = "[imiOrgType: invalid value. Should have a valid value.]"
                    return httpx.Response(400, json={"error": {"reason": reason}})
            for field in body.get("dataSchema") or [] if resource == "asset" else []:
                if not DISPLAY_NAME.fullmatch(field["displayName"]):
                    reason = "dataSchema.displayName: should only contain alphanumeric characters"
                    return httpx.Response(400, json={"error": {"reason": reason}})
            if resource == "entry-point" and "imiOrgType" in body:
                reason = "[imiOrgType: unsupported property.]"
                return httpx.Response(400, json={"error": {"reason": reason}})
            if resource == "entry-point" and body.get("flowId") and not body.get("flowTagId"):
                reason = "flowTagId: flowTag is null/empty or not valid for flowId"
                return httpx.Response(400, json={"error": {"reason": reason}})
            if resource == "multimedia-profile" and "manuallyAssignable" not in body:
                return httpx.Response(
                    400, json={"error": {"reason": "Manually Assignable missing"}}
                )
            item = {"id": str(uuid.uuid4()), **body}
            items.append(item)
            return httpx.Response(201, json=item)
        item = next((i for i in items if i["id"] == ident), None)
        if item is None:
            return httpx.Response(404)
        if request.method == "PATCH":
            item.update(body)
        if request.method == "DELETE":
            items.remove(item)
            return httpx.Response(204)
        return httpx.Response(200, json=item)

    def _flow(
        self, request: httpx.Request, ident: str | None, verb: str | None, body: Any
    ) -> httpx.Response:
        if (request.method, "flows") in self.refuse:
            return httpx.Response(400, json={"error": {"message": "refused by the fake"}})
        if ident is None and request.method == "GET":
            first = request.url.params.get("page", "0") == "0"
            listed = [{"id": i, "name": d.get("name")} for i, d in self.flows.items()]
            return httpx.Response(200, json=listed if first else [])
        if ident is None and verb == "import":
            if "nodes" not in body:  # Flow Designer's own file, as a tenant answered it
                reason = "The provided request body is not readable"
                return httpx.Response(400, json={"status": 400, "errors": [reason]})
            new = uuid.uuid4().hex[:24]
            self.flows[new] = body
            return httpx.Response(201, json={"flow": {"id": new, "name": body.get("name")}})
        if ident not in self.flows:
            return httpx.Response(404)
        if verb == "export":
            return httpx.Response(200, json=self.flows[ident])
        if verb == "publish":
            self.published.append(ident)
            return httpx.Response(200, json={"id": ident, "status": "Published"})
        if request.method == "DELETE":
            del self.flows[ident]
            return httpx.Response(200, json="deleted")
        return httpx.Response(405)


def _body(request: httpx.Request) -> Any:
    """Return the JSON a request carries: its body, or the JSON part of a multipart form."""
    if not request.content:
        return None
    text = request.content.decode()
    if request.headers.get("Content-Type", "").startswith("multipart/"):
        part = re.search(r"\{.*\}", text, re.DOTALL)
        return json.loads(part.group(0)) if part else None
    return json.loads(text)
