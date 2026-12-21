"""The synthetic booking of ADR 0139 wired from the settings: the CLI and the worker use it.

Both need the same target, HTTP clients and mailbox adapter; each used to be one more place to
forget a parameter (ADR 0005). ``flow_target`` reads the settings, ``run_flow`` runs one target.
"""

import httpx

from app.adapters.flow_check import FlowChecker, MailpitMailbox
from app.config import Settings
from app.domain.flow_check import FlowReport, FlowTarget

TIMEOUT = httpx.Timeout(20.0)
"""One answer of the environment or of the mailbox; a constant, not a setting: the run's own
wait (``FlowTarget.wait``) is what an operator tunes."""


def flow_target(settings: Settings) -> FlowTarget | None:
    """Return the test group's target of the settings, ``None`` when one part is missing."""
    group, address, mail_url = (
        settings.flow_check_group,
        settings.flow_check_email,
        settings.flow_check_mail_url,
    )
    if not (group and address and mail_url):
        return None
    return FlowTarget(settings.public_base_url, group, address, mail_url)


async def run_flow(target: FlowTarget) -> FlowReport:
    """Run the synthetic booking of ``target`` once."""
    async with (
        httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client,
        httpx.AsyncClient(timeout=TIMEOUT) as mail,
    ):
        origin = target.base_url.rstrip("/")
        mailbox = MailpitMailbox(mail, target.mail_url.rstrip("/"), origin)
        return await FlowChecker(client, mailbox, target).run()
