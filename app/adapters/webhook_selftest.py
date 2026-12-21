"""``webhooks-health``: send self-signed test events to OpenPlanner's own webhook endpoints.

The events go through ``WEBHOOK_BASE_URL``, the same way Webex and WxCC deliver them, so the
test covers DNS, the tunnel or proxy, the ``web`` container and the secret it verifies with.
Per endpoint two events are sent:

- signed with the secret of this environment: ``204`` proves delivery and verification;
- with a wrong signature: ``401`` proves that unsigned events are refused.

The ids in the events (``openplanner-selftest-<random>``) belong to no meeting and no task:
OpenPlanner acknowledges them as unknown and changes nothing. No bearer token is sent, and the
secrets themselves never leave this process; only the HMAC is in a header.

    POST {base}/webhooks/webex  X-Spark-Signature (HMAC-SHA1)        meetings/ended
    POST {base}/webhooks/wxcc   X-WebexCC-Signature (HMAC-SHA256)    task:ended, +timestamp

A signed test event is answered with the address the application saw the call come from
(``SOURCE_HEADER``, ADR 0124 point 11), shown beside the delivery: the way to see, before relying
on a list of networks, whether the chain between the platform and this server keeps the caller's
address. When the webhooks have a name of their own (``WEBHOOK_BASE_URL``), one more event, with a
wrong signature, goes to ``/webhooks/webex`` on the portal's name: that name must not serve it.

An organisation's own addresses (ADR 0131 point 11) are tested the same way, at their own paths
and with their own secrets, and so is its address of a conversation's messages for the group
check of a conversation (ADR 0123 step 7d): a ``task-message:append-failed`` that names a test
task, signed with the message secret. There the gate recognises a signed test event by its id
(``is_self_test``) and records it as a test, never as unknown work; a list of networks that
applies to the address refuses this server's own call for the network (``network_refused``).
"""

import secrets
from dataclasses import asdict, dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

import httpx

from app.adapters.diagnostics import CheckResult
from app.adapters.webhooks import (
    SELFTEST_PREFIX,
    SOURCE_HEADER,
    WEBEX_PATH,
    WXCC_INBOUND,
    event_body,
    sign_webex,
    sign_wxcc,
)
from app.domain.networks import address_of


class Outcome(StrEnum):
    """What a test delivery showed (a code; the text is chosen where it is shown)."""

    DELIVERED = "delivered"
    REFUSED = "refused"
    SIGNATURE_REFUSED = "signature_refused"
    UNSIGNED_ACCEPTED = "unsigned_accepted"
    NOT_FOUND = "not_found"
    NETWORK_REFUSED = "network_refused"
    PORTAL_REFUSES = "portal_refuses"
    PORTAL_SERVES = "portal_serves"
    RATE_LIMITED = "rate_limited"
    PROXY_ERROR = "proxy_error"
    UNREACHABLE = "unreachable"
    UNEXPECTED = "unexpected"


HINTS = {
    Outcome.DELIVERED: "delivered and verified (204)",
    Outcome.REFUSED: "an event with a wrong signature is refused (401)",
    Outcome.SIGNATURE_REFUSED: "signature refused: the secret in this environment differs from "
    "the web container's (WEBEX_WEBHOOK_SECRET / WXCC_WEBHOOK_SECRET; for WxCC also the clock)",
    Outcome.UNSIGNED_ACCEPTED: "an event with a wrong signature was accepted: verification is off",
    Outcome.NOT_FOUND: "not found: the web container has no secret for this endpoint, or "
    "WEBHOOK_BASE_URL does not reach OpenPlanner",
    Outcome.PORTAL_REFUSES: "the portal's name does not serve /webhooks/*, as it should",
    Outcome.PORTAL_SERVES: "the portal's name still serves /webhooks/*: the webhook host is not "
    "the only name that takes webhooks (the proxy's rule, docs/install.md; or your own proxy's)",
    Outcome.NETWORK_REFUSED: "refused for the network (403): a list of allowed networks applies "
    "to this address and holds the platform's ranges, not this server's address",
    Outcome.RATE_LIMITED: "rate limited: try again in a minute",
    Outcome.PROXY_ERROR: "proxy or tunnel error: is the tunnel running and pointing at web:8000?",
    Outcome.UNREACHABLE: "unreachable: check DNS and the tunnel for WEBHOOK_BASE_URL",
    Outcome.UNEXPECTED: "unexpected status: check what answers on WEBHOOK_BASE_URL",
}
"""Operator text for the command line; the admin portal translates the codes itself."""


@dataclass(frozen=True)
class Delivery:
    """One test delivery: endpoint, signed or not, HTTP status and outcome."""

    endpoint: str
    signed: bool
    status: int | None
    outcome: Outcome
    detail: str = ""
    """The network error's class name for an unreachable endpoint."""
    path: str = ""
    """The address it went to (an organisation's own, ADR 0131); empty: ``/webhooks/{endpoint}``,
    as reports stored before it say."""
    seen: str = ""
    """The address the application says it saw the call come from, for a signed test event that
    was delivered; empty otherwise (ADR 0124 point 11)."""
    expected: tuple[Outcome, ...] = ()
    """The outcomes that are the right answer when it is not the usual one for a signed or a
    wrongly signed event (the portal's name is right to refuse)."""

    @property
    def address(self) -> str:
        """The address it went to, for the page and the command line."""
        return self.path or f"/webhooks/{self.endpoint}"

    @property
    def ok(self) -> bool:
        """Whether the endpoint behaved as it should for this event."""
        if self.expected:
            return self.outcome in self.expected
        return self.outcome is (Outcome.DELIVERED if self.signed else Outcome.REFUSED)


async def self_test(
    http: httpx.AsyncClient,
    base_url: str,
    *,
    webex_secret: str | None,
    wxcc_secret: str | None,
    now: datetime,
    webex_path: str = WEBEX_PATH,
    wxcc_path: str = WXCC_INBOUND.registered_path,
    message_path: str | None = None,
    message_secret: str | None = None,
    portal_base: str | None = None,
) -> list[Delivery]:
    """Send the test events for every endpoint whose secret is configured here.

    ``webex_path`` and ``wxcc_path`` are the addresses tested: the installation's by default, or
    an organisation's own (ADR 0131 point 11). ``message_path`` is an organisation's address of
    a conversation's messages (ADR 0124 point 15), tested under ``message_secret`` with a
    refused message of a task no booking has (``task-message:append-failed`` names only the
    task, so it carries no text and the gate records it as a test, ``is_self_test``).
    ``portal_base`` is the portal's name when the webhooks have one of their own: a wrongly
    signed event for the video platform's address goes there too, and the answer says whether
    that name still serves webhooks.
    """
    base = base_url.rstrip("/")
    results = []
    for signed in (True, False) if webex_secret is not None else ():
        body = event_body({"resource": "meetings", "event": "ended", "data": {"id": _test_id()}})
        key = webex_secret if signed and webex_secret else secrets.token_hex(16)
        headers = sign_webex(body, key)
        results.append(await _deliver(http, base, webex_path, "webex", signed, body, headers))
    if wxcc_secret is not None:
        results += await _wxcc_pair(http, base, wxcc_path, "wxcc", "task:ended", wxcc_secret, now)
    if message_path is not None and message_secret is not None:
        results += await _wxcc_pair(
            http, base, message_path, "messages", MESSAGE_TEST_EVENT, message_secret, now
        )
    # Only with the Webex secret: the probe asks whether the portal's name serves the address of
    # the video platform, which exists only while it has a secret; without one the application
    # answers 404 itself, and a 404 from the portal's name would prove nothing.
    if portal_base and webex_secret is not None:
        results.append(await _probe_portal(http, portal_base.rstrip("/")))
    return results


async def _wxcc_pair(
    http: httpx.AsyncClient,
    base: str,
    path: str,
    endpoint: str,
    event_type: str,
    secret: str,
    now: datetime,
) -> list[Delivery]:
    """Send one WxCC event of a task nobody has, signed with ``secret`` and wrongly signed."""
    results = []
    for signed in (True, False):
        stamp = int(now.timestamp() * 1000)
        data = {"taskId": _test_id()}
        body = event_body({"type": event_type, "comciscotimestamp": stamp, "data": data})
        key = secret if signed and secret else secrets.token_hex(16)
        headers = sign_wxcc(body, key, stamp)
        results.append(await _deliver(http, base, path, endpoint, signed, body, headers))
    return results


MESSAGE_TEST_EVENT = "task-message:append-failed"
"""The message event the test sends: the one kind that names a task and no text."""


def _test_id() -> str:
    """Return an id that no meeting or task has."""
    return f"{SELFTEST_PREFIX}{secrets.token_hex(8)}"


async def _deliver(
    http: httpx.AsyncClient,
    base: str,
    path: str,
    endpoint: str,
    signed: bool,
    body: bytes,
    headers: dict[str, str],
) -> Delivery:
    """Post one test event and classify the answer.

    The path is kept only when it is not the installation's own, so reports read as before.
    """
    kept = "" if path in (WEBEX_PATH, WXCC_INBOUND.registered_path) else path
    try:
        response = await http.post(
            f"{base}{path}",
            content=body,
            headers=headers | {"Content-Type": "application/json"},
            follow_redirects=False,
        )
    except httpx.HTTPError as error:
        return Delivery(endpoint, signed, None, Outcome.UNREACHABLE, type(error).__name__, kept)
    status = response.status_code
    seen = _seen_by_the_application(response) if signed and status == 204 else ""
    return Delivery(endpoint, signed, status, _outcome(status, signed), path=kept, seen=seen)


def _seen_by_the_application(response: httpx.Response) -> str:
    """Return the address a verified test event was answered with, or nothing for anything else.

    Only a plain IP address is kept, in its canonical form: the answer comes from the server this
    test is about, but it is shown on a page, printed and stored, so nothing else of it is (an
    IPv6 scope id such as ``fe80::1%x`` would carry any text).
    """
    seen = response.headers.get(SOURCE_HEADER, "")
    parsed = address_of(seen) if "%" not in seen else None
    return str(parsed) if parsed is not None else ""


async def _probe_portal(http: httpx.AsyncClient, portal_base: str) -> Delivery:
    """Ask the portal's name for the video platform's address with a wrong signature.

    The webhooks have a name of their own, so the portal's name must not serve them (ADR 0124
    point 11): a 404 is the right answer, and so is a name that cannot be reached from here, as an
    internal one is meant to be (the runbook says so). One that answers as the gate would (401,
    204, 403 and the like) still takes webhooks.
    """
    body = event_body({"resource": "meetings", "event": "ended", "data": {"id": _test_id()}})
    headers = sign_webex(body, secrets.token_hex(16)) | {"Content-Type": "application/json"}
    address = f"{portal_base}{WEBEX_PATH}"
    good = (Outcome.PORTAL_REFUSES, Outcome.UNREACHABLE)
    try:
        response = await http.post(address, content=body, headers=headers, follow_redirects=False)
    except httpx.HTTPError as error:
        return Delivery(
            "portal", False, None, Outcome.UNREACHABLE, type(error).__name__, address, expected=good
        )
    status = response.status_code
    return Delivery("portal", False, status, _portal_outcome(status), path=address, expected=good)


def _portal_outcome(status: int) -> Outcome:
    """Return what the portal's name answering ``status`` to a webhook means.

    A 404 (or a 405 or 421) is a name that does not serve it; an answer of the gate itself (204,
    401, 403, 400, 415, 413, 429) is a name that does.
    """
    if status in (404, 405, 421):
        return Outcome.PORTAL_REFUSES
    if status in (204, 400, 401, 403, 413, 415, 429):
        return Outcome.PORTAL_SERVES
    return Outcome.PROXY_ERROR if status >= 500 else Outcome.UNEXPECTED


def _outcome(status: int, signed: bool) -> Outcome:
    """Return what ``status`` means for a signed or a wrongly signed event."""
    if status == 204:
        return Outcome.DELIVERED if signed else Outcome.UNSIGNED_ACCEPTED
    if status == 401:
        return Outcome.SIGNATURE_REFUSED if signed else Outcome.REFUSED
    if status == 404:
        return Outcome.NOT_FOUND
    if status == 403:
        return Outcome.NETWORK_REFUSED
    if status == 429:
        return Outcome.RATE_LIMITED
    if status >= 500:
        return Outcome.PROXY_ERROR
    return Outcome.UNEXPECTED


def deliveries_passed(results: list[Delivery]) -> bool:
    """Whether there was something to test and every endpoint behaved as it should."""
    return bool(results) and all(result.ok for result in results)


def delivery_checks(results: list[Delivery]) -> list[CheckResult]:
    """Return the deliveries as ``wxcc-check``-style result lines."""
    checks = []
    for r in results:
        name = f"POST {r.address} ({'signed' if r.signed else 'wrong signature'})"
        hint = HINTS[r.outcome] + (f" ({r.detail})" if r.detail else "")
        if r.seen:
            hint += f"; the application saw the call come from {r.seen}"
        checks.append(CheckResult(name, r.status, r.ok, hint))
    return checks


def deliveries_to_report(results: list[Delivery]) -> dict[str, Any]:
    """Return the deliveries as JSON-safe data for the admin portal."""
    return {"deliveries": [asdict(r) for r in results]}


def deliveries_from_report(report: dict[str, Any]) -> list[Delivery]:
    """Rebuild deliveries stored by ``deliveries_to_report``."""
    return [
        Delivery(
            **(
                d
                | {
                    "outcome": Outcome(d["outcome"]),
                    "expected": tuple(Outcome(o) for o in d.get("expected", ())),
                }
            )
        )
        for d in report.get("deliveries", [])
    ]
