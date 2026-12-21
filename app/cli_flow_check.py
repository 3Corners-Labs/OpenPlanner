"""``flow-check``: the trial booking of a test group, by hand (ADR 0139 point 11).

The same run the worker does after every update, for an operator who wants the report now. It
prints one line of codes and exits 0 when every step that ran went well. Host access is the
authorisation, as for the other commands; it writes no event, so only the worker's next run
closes an open alert.
"""

import argparse
import asyncio
import sys
from dataclasses import replace
from datetime import timedelta

from app.config import Settings
from app.domain.flow_check import FlowTarget
from app.flow_check_wiring import flow_target, run_flow


def add_arguments(command: argparse.ArgumentParser) -> None:
    """Add the options of ``flow-check``; each overrides its setting."""
    command.add_argument("--base-url", help="the environment's public address (default: setting)")
    command.add_argument("--group", help="the test group's slug (default: FLOW_CHECK_GROUP)")
    command.add_argument("--email", help="the test address (default: FLOW_CHECK_EMAIL)")
    command.add_argument("--mail-url", help="the test mailbox API (default: FLOW_CHECK_MAIL_URL)")
    command.add_argument(
        "--expect-launch-app", action="store_true", help="the group joins by the browser (ADR 0075)"
    )
    command.add_argument("--wait", type=int, help="seconds to wait for the mail and the meeting")


def target_of(settings: Settings, args: argparse.Namespace) -> FlowTarget | None:
    """Return the target of the settings with the options laid over it, ``None`` if incomplete."""
    group = args.group or settings.flow_check_group
    address = args.email or settings.flow_check_email
    mail_url = args.mail_url or settings.flow_check_mail_url
    if not (group and address and mail_url):
        return None
    target = flow_target(settings) or FlowTarget(settings.public_base_url, group, address, mail_url)
    target = replace(
        target,
        base_url=args.base_url or target.base_url,
        group=group,
        address=address,
        mail_url=mail_url,
        expect_launch_app=args.expect_launch_app or target.expect_launch_app,
    )
    return replace(target, wait=timedelta(seconds=args.wait)) if args.wait else target


def run(settings: Settings, args: argparse.Namespace) -> int:
    """Run ``flow-check``: one line of codes, exit 0 when every step went well."""
    target = target_of(settings, args)
    if target is None:
        sys.stdout.write("flow-check: needs --group, --email and --mail-url (or their settings)\n")
        return 2
    report = asyncio.run(run_flow(target))
    sys.stdout.write(f"{report.line()}\n")
    return 0 if report.ok else 1
