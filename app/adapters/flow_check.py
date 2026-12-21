"""The synthetic booking of ADR 0139 point 11: a participant's journey against a real environment.

``FlowChecker`` does what a participant does, over HTTP and with the environment's test mailbox:

    GET /g/{slug}                  the first free time (a button of the picker) of the test group
    POST /g/{slug}/book            book it as the test address
    mailbox                        the confirmation mail and its management link
    GET /b/{token}, POST confirm   open the link and confirm
    GET /b/m/{ref}/join            a meeting and a join link exist (polled; the worker makes it)
    GET /b/m/{ref}/join/go         ``launchApp=true`` survives, when the join page is open
    POST /b/m/{ref}/cancel         cancel, so the test group's slot is free again

Whatever happens, a booking whose management link arrived is cancelled and the mailbox is
cleared of the test address; a booking that never got its mail stays pending until its
confirm-by time, so a test group needs a short one. Only a test group and a test address are
booked: the caller names both. The report holds step names and codes, never a link, a token or
an address.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import httpx

from app.domain.calls import keeps_browser_params
from app.domain.flow_check import FlowReport, FlowStep, FlowTarget, Mailbox

SLOT_BUTTON = re.compile(r'name="start" value="([^"]+)"')
MANAGEMENT_LINK = re.compile(r"(https?://[^\s/]+)/b/([A-Za-z0-9_-]{16,})")
"""A management link: the origin, then the token (the pattern stays static, V1.2.9)."""
JOIN_STATE = re.compile(r'data-join-state="([a-z_]+)"')
MEETING_STATES = frozenset({"too_early", "open"})
"""The join page states that mean a meeting and a join link exist."""
FIELDS = {"first_name": "Flowcheck", "last_name": "Test", "phone": ""}
"""The test participant's name; the address is the target's."""
SKIPPED = "skipped"
"""What a step answers when it was left out on purpose; a failure code is never this."""

Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class MailpitMailbox:
    """The Mailpit of a test environment (its API is never published).

    Args:
        client: An HTTP client to the mailbox's API.
        base_url: Its address, e.g. ``http://mailpit.openplanner.svc:8025``.
        origin: The environment's public address; only a link of that origin is a link of ours.
    """

    client: httpx.AsyncClient
    base_url: str
    origin: str

    async def _messages(self, address: str) -> list[dict[str, object]]:
        """Return the mails addressed to exactly ``address`` (Mailpit's search is a substring)."""
        found = await self.client.get(
            f"{self.base_url}/api/v1/search", params={"query": f'to:"{address}"', "limit": 50}
        )
        found.raise_for_status()
        wanted = address.lower()
        return [
            message
            for message in found.json().get("messages", [])
            if any(to.get("Address", "").lower() == wanted for to in message.get("To", []))
        ]

    async def management_token(self, address: str) -> str | None:
        """Return the management token in the newest mail to ``address``, if one arrived."""
        messages = await self._messages(address)
        if not messages:
            return None
        message = await self.client.get(f"{self.base_url}/api/v1/message/{messages[0]['ID']}")
        message.raise_for_status()
        for origin, token in MANAGEMENT_LINK.findall(message.json().get("Text", "")):
            if origin == self.origin:  # only a link of our own environment
                return str(token)
        return None

    async def clear(self, address: str) -> None:
        """Delete exactly the mails to ``address``."""
        ids = [str(message["ID"]) for message in await self._messages(address)]
        if ids:
            deleted = await self.client.request(
                "DELETE", f"{self.base_url}/api/v1/messages", json={"IDs": ids}
            )
            deleted.raise_for_status()


@dataclass
class _Journey:
    """What one run learned on the way; a new one starts every run."""

    start: str = ""
    token: str | None = None
    page: str | None = None
    state: str = ""
    booked: bool = False


class FlowChecker:
    """Runs the synthetic booking of one test group.

    Args:
        client: An HTTP client without redirects, to the environment's public address.
        mailbox: The environment's test mailbox.
        target: What to book.
        sleep: Waits one second; replaced in tests.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        mailbox: Mailbox,
        target: FlowTarget,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        """Store the collaborators."""
        self._client = client
        self._mailbox = mailbox
        self._target = target
        self._base = target.base_url.rstrip("/")
        self._tries = max(int(target.wait.total_seconds()), 1)
        self._sleep = sleep

    async def run(self) -> FlowReport:
        """Run the journey; cancel what it booked and clear the mailbox, whatever happened."""
        journey = _Journey()
        passed: list[FlowStep] = []
        skipped: list[FlowStep] = []
        failed: FlowStep | None = None
        code = ""
        current = FlowStep.SLOT
        try:
            for current, action in self._steps(journey):
                result = await action()
                if result == SKIPPED:
                    skipped.append(current)
                elif result:
                    failed, code = current, result
                    break
                else:
                    passed.append(current)
        except httpx.HTTPError as error:
            failed, code = current, f"network_{type(error).__name__.lower()}"
        finally:
            await self._tidy(journey, cancelled=FlowStep.CANCEL in passed)
        return FlowReport(tuple(passed), failed, code, tuple(skipped))

    def _steps(self, journey: _Journey) -> list[tuple[FlowStep, Callable[[], Awaitable[str]]]]:
        """Return the steps in order, each answering ``""`` (passed), ``SKIPPED`` or a code."""
        return [
            (FlowStep.SLOT, lambda: self._slot(journey)),
            (FlowStep.BOOK, lambda: self._book(journey)),
            (FlowStep.MAIL, lambda: self._mail(journey)),
            (FlowStep.CONFIRM, lambda: self._confirm(journey)),
            (FlowStep.MEETING, lambda: self._meeting(journey)),
            (FlowStep.LAUNCH_APP, lambda: self._launch_app(journey)),
            (FlowStep.CANCEL, lambda: self._cancel(journey)),
        ]

    def _same_origin(self) -> dict[str, str]:
        return {"origin": self._base, "sec-fetch-site": "same-origin"}

    async def _slot(self, journey: _Journey) -> str:
        page = await self._client.get(f"{self._base}/g/{self._target.group}")
        if page.status_code != 200:
            return f"http_{page.status_code}"
        found = SLOT_BUTTON.search(page.text)
        if found is None and "data-video-unavailable" in page.text:  # ADR 0139 step 3's page
            return "video_unavailable"
        if found is None:
            return "no_slot"
        journey.start = found.group(1)
        return ""

    async def _book(self, journey: _Journey) -> str:
        posted = await self._client.post(
            f"{self._base}/g/{self._target.group}/book",
            data={"start": journey.start, "email": self._target.address, **FIELDS},
            headers=self._same_origin(),
        )
        if posted.status_code == 303:
            journey.booked = True
            return ""
        return "video_unavailable" if posted.status_code == 409 else f"http_{posted.status_code}"

    async def _mail(self, journey: _Journey) -> str:
        for _ in range(self._tries):
            journey.token = await self._mailbox.management_token(self._target.address)
            if journey.token:
                return ""
            await self._sleep(1)
        return "no_mail"

    async def _open(self, token: str) -> str | None:
        """Open the management link; return the booking's page path, ``None`` if it is not one."""
        opened = await self._client.get(f"{self._base}/b/{token}")
        location = opened.headers.get("location", "")
        if opened.status_code == 303 and location.startswith("/b/m/"):
            return str(location.split("?", 1)[0])
        return None

    async def _confirm(self, journey: _Journey) -> str:
        journey.page = await self._open(journey.token or "")
        if journey.page is None:
            return "link_not_accepted"
        confirmed = await self._client.post(
            f"{self._base}{journey.page}/confirm", headers=self._same_origin()
        )
        done = confirmed.status_code == 303 and confirmed.headers.get("location", "").endswith(
            "status=confirmed"
        )
        return "" if done else f"http_{confirmed.status_code}"

    async def _join_state(self, journey: _Journey) -> str:
        page = await self._client.get(f"{self._base}{journey.page}/join")
        found = JOIN_STATE.search(page.text)
        return found.group(1) if found else f"http_{page.status_code}"

    async def _meeting(self, journey: _Journey) -> str:
        state = ""
        for _ in range(self._tries):
            state = await self._join_state(journey)
            if state in MEETING_STATES:
                journey.state = state
                return ""
            await self._sleep(1)
        return state if state.startswith("http_") else "no_meeting"

    async def _launch_app(self, journey: _Journey) -> str:
        if not self._target.expect_launch_app or journey.state != "open":
            return SKIPPED  # the join page opens 15 minutes before the start
        go = await self._client.get(f"{self._base}{journey.page}/join/go")
        kept = go.status_code == 303 and keeps_browser_params(go.headers.get("location", ""))
        return "" if kept else "launch_app_missing"

    async def _cancel(self, journey: _Journey) -> str:
        return "" if await self._cancelled(journey.page) else "cancel_failed"

    async def _cancelled(self, page: str | None) -> bool:
        done = await self._client.post(f"{self._base}{page}/cancel", headers=self._same_origin())
        return done.status_code == 303 and done.headers.get("location", "").endswith(
            "status=cancelled"
        )

    async def _tidy(self, journey: _Journey, *, cancelled: bool) -> None:
        """Cancel a booking the journey left open and clear the test mailbox; never raises."""
        try:
            if journey.booked and not cancelled:
                token = journey.token or await self._mailbox.management_token(self._target.address)
                page = journey.page or (await self._open(token) if token else None)
                if page is not None:
                    await self._cancelled(page)
        except httpx.HTTPError:
            pass  # the report already says what went wrong
        try:
            await self._mailbox.clear(self._target.address)
        except httpx.HTTPError:
            pass  # down or refusing: the mail step says so; the next run reads the newest mail
