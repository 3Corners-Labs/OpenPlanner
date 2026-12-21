"""The synthetic booking of ADR 0139 point 11: a participant's journey against a real environment.

``FlowChecker`` does what a participant does, over HTTP and with the environment's test mailbox:

    GET /g/{slug}                  the first free time (a button of the picker) of the test group
    POST /g/{slug}/book            book it as the test address
    mailbox                        the confirmation mail and its management link
    GET /b/{token}, POST confirm   open the link and confirm
    GET /b/m/{ref}/join            a meeting and a join link exist (polled; the worker makes it)
    GET /b/m/{ref}/join/go         ``launchApp=true`` survives, when the join page is open
    POST /b/m/{ref}/cancel         cancel, so the test group's slot is free again

Whatever happens, a booking that was made is cancelled and the mailbox cleared of the test
address. Only a test group and a test address are booked: the caller names both. The report
holds step names and codes, never a link, a token or an address.
"""

import asyncio
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta

import httpx

from app.domain.flow_check import FlowReport, FlowStep, Mailbox, keeps_launch_app

SLOT_BUTTON = re.compile(r'name="start" value="([^"]+)"')
TOKEN_LINK = re.compile(r"/b/([A-Za-z0-9_-]{16,})")
JOIN_STATE = re.compile(r'data-join-state="([a-z_]+)"')
MEETING_STATES = frozenset({"too_early", "open"})
"""The join page states that mean a meeting and a join link exist."""
FIELDS = {"first_name": "Flowcheck", "last_name": "Test", "phone": ""}
"""The test participant's name; the address is the caller's."""


@dataclass(frozen=True)
class MailpitMailbox:
    """The Mailpit of a test environment (its API is never published).

    Args:
        client: An HTTP client to the mailbox's API.
        base_url: Its address, e.g. ``http://mailpit.openplanner.svc:8025``.
    """

    client: httpx.AsyncClient
    base_url: str

    async def management_token(self, address: str) -> str | None:
        """Return the management token in the newest mail to ``address``, if one arrived."""
        found = await self.client.get(
            f"{self.base_url}/api/v1/search", params={"query": f"to:{address}", "limit": 1}
        )
        found.raise_for_status()
        messages = found.json().get("messages", [])
        if not messages:
            return None
        message = await self.client.get(f"{self.base_url}/api/v1/message/{messages[0]['ID']}")
        message.raise_for_status()
        match = TOKEN_LINK.search(message.json().get("Text", ""))
        return match.group(1) if match else None

    async def clear(self, address: str) -> None:
        """Delete every mail to ``address``."""
        await self.client.delete(
            f"{self.base_url}/api/v1/search", params={"query": f"to:{address}"}
        )


class FlowChecker:
    """Runs the synthetic booking of one test group.

    Args:
        client: An HTTP client without redirects, to the environment's public address.
        base_url: That address (the origin of the form post).
        group: The test group's slug.
        address: The test address; its mail arrives in ``mailbox``.
        mailbox: The environment's test mailbox.
        expect_launch_app: Whether the group joins by the browser (ADR 0075): then the join
            redirect must keep ``launchApp=true``.
        wait: How long to wait for the mail and for the meeting.
        sleep: Waits one second; replaced in tests.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        base_url: str,
        group: str,
        address: str,
        mailbox: Mailbox,
        *,
        expect_launch_app: bool = False,
        wait: timedelta = timedelta(seconds=90),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        """Store the collaborators."""
        self._client = client
        self._base = base_url.rstrip("/")
        self._group = group
        self._address = address
        self._mailbox = mailbox
        self._expect_launch_app = expect_launch_app
        self._tries = max(int(wait.total_seconds()), 1)
        self._sleep = sleep
        self._passed: list[FlowStep] = []
        self._skipped: list[FlowStep] = []
        self._page: str | None = None
        self._start = ""
        self._token: str | None = None
        self._state = ""

    def _same_origin(self) -> dict[str, str]:
        return {"origin": self._base, "sec-fetch-site": "same-origin"}

    def _fail(self, step: FlowStep, code: str) -> FlowReport:
        return FlowReport(tuple(self._passed), step, code, tuple(self._skipped))

    async def run(self) -> FlowReport:
        """Run the journey; cancel what it booked and clear the mailbox, whatever happened."""
        self._passed, self._skipped, self._page = [], [], None
        self._token = None
        try:
            report = await self._journey()
        except httpx.HTTPError as error:
            report = self._fail(self._next(), f"network_{type(error).__name__.lower()}")
        finally:
            await self._tidy()
        return report

    def _next(self) -> FlowStep:
        """Return the step after the last one that passed."""
        order = list(FlowStep)
        return order[min(len(self._passed), len(order) - 1)]

    async def _journey(self) -> FlowReport:
        for step in (
            self._slot,
            self._book,
            self._mail,
            self._confirm,
            self._meeting,
            self._launch_app,
            self._cancel,
        ):
            failure = await step()
            if failure is not None:
                return failure
        return FlowReport(tuple(self._passed), None, "", tuple(self._skipped))

    async def _slot(self) -> FlowReport | None:
        page = await self._client.get(f"{self._base}/g/{self._group}")
        if page.status_code != 200:
            return self._fail(FlowStep.SLOT, f"http_{page.status_code}")
        found = SLOT_BUTTON.search(page.text)
        if found is None and "data-video-unavailable" in page.text:  # ADR 0139 step 3's page
            return self._fail(FlowStep.SLOT, "video_unavailable")
        if found is None:
            return self._fail(FlowStep.SLOT, "no_slot")
        self._start = found.group(1)
        self._passed.append(FlowStep.SLOT)
        return None

    async def _book(self) -> FlowReport | None:
        posted = await self._client.post(
            f"{self._base}/g/{self._group}/book",
            data={"start": self._start, "email": self._address, **FIELDS},
            headers=self._same_origin(),
        )
        if posted.status_code != 303:
            code = (
                "video_unavailable" if posted.status_code == 409 else f"http_{posted.status_code}"
            )
            return self._fail(FlowStep.BOOK, code)
        self._passed.append(FlowStep.BOOK)
        return None

    async def _mail(self) -> FlowReport | None:
        for _ in range(self._tries):
            self._token = await self._mailbox.management_token(self._address)
            if self._token:
                self._passed.append(FlowStep.MAIL)
                return None
            await self._sleep(1)
        return self._fail(FlowStep.MAIL, "no_mail")

    async def _confirm(self) -> FlowReport | None:
        opened = await self._client.get(f"{self._base}/b/{self._token}")
        location = opened.headers.get("location", "")
        if opened.status_code != 303 or not location.startswith("/b/m/"):
            return self._fail(FlowStep.CONFIRM, f"link_http_{opened.status_code}")
        self._page = location.split("?", 1)[0]
        confirmed = await self._client.post(
            f"{self._base}{self._page}/confirm", headers=self._same_origin()
        )
        if confirmed.status_code != 303 or not confirmed.headers.get("location", "").endswith(
            "status=confirmed"
        ):
            return self._fail(FlowStep.CONFIRM, f"http_{confirmed.status_code}")
        self._passed.append(FlowStep.CONFIRM)
        return None

    async def _join_state(self) -> str:
        page = await self._client.get(f"{self._base}{self._page}/join")
        found = JOIN_STATE.search(page.text)
        return found.group(1) if found else f"http_{page.status_code}"

    async def _meeting(self) -> FlowReport | None:
        state = ""
        for _ in range(self._tries):
            state = await self._join_state()
            if state in MEETING_STATES:
                self._state = state
                self._passed.append(FlowStep.MEETING)
                return None
            await self._sleep(1)
        return self._fail(FlowStep.MEETING, state if state.startswith("http_") else "no_meeting")

    async def _launch_app(self) -> FlowReport | None:
        if not self._expect_launch_app or self._state != "open":
            self._skipped.append(FlowStep.LAUNCH_APP)  # the join page opens 15 minutes before
            return None
        go = await self._client.get(f"{self._base}{self._page}/join/go")
        if go.status_code != 303 or not keeps_launch_app(go.headers.get("location", "")):
            return self._fail(FlowStep.LAUNCH_APP, "launch_app_missing")
        self._passed.append(FlowStep.LAUNCH_APP)
        return None

    async def _cancel(self) -> FlowReport | None:
        if not await self._cancelled():
            return self._fail(FlowStep.CANCEL, "cancel_failed")
        self._passed.append(FlowStep.CANCEL)
        return None

    async def _cancelled(self) -> bool:
        if self._page is None:
            return True
        done = await self._client.post(
            f"{self._base}{self._page}/cancel", headers=self._same_origin()
        )
        return done.status_code == 303 and done.headers.get("location", "").endswith(
            "status=cancelled"
        )

    async def _tidy(self) -> None:
        """Cancel a booking the journey left open and clear the test mailbox."""
        if FlowStep.CANCEL not in self._passed:
            try:
                await self._cancelled()
            except httpx.HTTPError:
                pass  # the report already says what went wrong
        await self._mailbox.clear(self._address)
