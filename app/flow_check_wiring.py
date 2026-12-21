"""The synthetic booking of ADR 0139 wired from the settings: the CLI and the worker use it.

Both need the same HTTP clients and the same mailbox adapter; each used to be one more place to
forget a parameter (ADR 0005). ``flow_checker`` builds the run, ``None`` when the environment has
no test group, test address and mailbox.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta

import httpx

from app.adapters.flow_check import FlowChecker, MailpitMailbox
from app.config import Settings
from app.domain.flow_check import FlowReport

TIMEOUT = httpx.Timeout(20.0)


@asynccontextmanager
async def flow_checker(
    settings: Settings,
    *,
    base_url: str | None = None,
    group: str | None = None,
    address: str | None = None,
    mail_url: str | None = None,
    expect_launch_app: bool = False,
    wait: timedelta = timedelta(seconds=90),
) -> AsyncIterator[FlowChecker | None]:
    """Yield the run of the settings (or the given overrides), ``None`` when one part is missing."""
    group = group or settings.flow_check_group
    address = address or settings.flow_check_email
    mail_url = mail_url or settings.flow_check_mail_url
    if not (group and address and mail_url):
        yield None
        return
    async with (
        httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client,
        httpx.AsyncClient(timeout=TIMEOUT) as mail,
    ):
        yield FlowChecker(
            client,
            base_url or settings.public_base_url,
            group,
            address,
            MailpitMailbox(mail, mail_url.rstrip("/")),
            expect_launch_app=expect_launch_app,
            wait=wait,
        )


async def run_flow_check(settings: Settings, **overrides: object) -> FlowReport | None:
    """Run the synthetic booking once; ``None`` when the environment has none configured."""
    async with flow_checker(settings, **overrides) as checker:  # type: ignore[arg-type]
        return await checker.run() if checker else None
