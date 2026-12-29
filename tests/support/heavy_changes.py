"""Forms and steps of heavy changes that several test modules send (ADR 0162)."""

import json
import re
from dataclasses import replace

from app.domain.authorization import Role
from app.domain.staff import StaffMember
from tests.support.admin_site import SAME_ORIGIN, Site
from tests.support.domain import NOW

LOGGING = "/admin/logging"
HEC_TOKEN = "hec-token-0123456789"
NEW_DESTINATION = {
    "name": "Splunk production",
    "kind": "splunk_hec",
    "address": "https://splunk.example.org:8088",
    "secret": HEC_TOKEN,
    "index": "openplanner",
    "source": "",
    "min_level": "warning",
    "category_audit": "on",
    "category_security": "on",
}
PLATFORM = "/admin/settings/configuration"
PASSPHRASE = "a long enough passphrase"
NEW_CLIENT = {
    "name": "WxCC AI Agent",
    "organisation": "demo",
    "lifetime_days": "90",
    "scope.availability:read": "on",
    "group.demo": "on",
    "networks": "198.51.100.0/24",
}


async def create_destination(site: Site, **overrides: str) -> str:
    """Create a destination through the form; return the page of the destination."""
    data = {**NEW_DESTINATION, **overrides}
    response = await site.client.post(LOGGING, data=data, headers=SAME_ORIGIN)
    assert response.status_code == 303, response.text
    location = response.headers["location"]
    assert re.fullmatch(r"/admin/logging/\d+\?done=logging_created", location)
    return location.split("?")[0]


async def register_client(site: Site) -> tuple[str, str]:
    """Create a client through the form; return its id and the secret from the page."""
    response = await site.client.post("/admin/api/clients", data=NEW_CLIENT, headers=SAME_ORIGIN)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    client_id = re.search(r"opc_[A-Za-z0-9_-]+", response.text)
    secret = re.search(r"ops_[A-Za-z0-9_-]+", response.text)
    assert client_id is not None
    assert secret is not None
    return client_id.group(0), secret.group(0)


async def export(site: Site, prefix: str = PLATFORM, **form: str) -> dict[str, object]:
    response = await site.client.post(f"{prefix}/export", data=form, headers=SAME_ORIGIN)
    assert response.status_code == 200, response.text
    return json.loads(response.content)  # type: ignore[no-any-return]


async def plan(site: Site, document: dict[str, object], prefix: str = PLATFORM, **form: str):
    return await site.client.post(
        f"{prefix}/plan",
        files={"document": ("config.json", json.dumps(document).encode(), "application/json")},
        data=form,
        headers=SAME_ORIGIN,
    )


def token_of(page: str) -> str:
    match = re.search(r'name="token" value="([^"]+)"', page)
    assert match, page
    return match.group(1)


def person(subject: str, email: str | None, *roles: Role, **update: object) -> StaffMember:
    known = StaffMember(
        subject, subject, frozenset(roles or {Role.SUPERUSER}), frozenset(), NOW, NOW, NOW
    )
    return replace(known, email=email, **update)  # type: ignore[arg-type]
