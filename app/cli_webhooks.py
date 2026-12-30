"""``webhooks-list --organisation`` and ``webhooks-reset --organisation`` (ADR 0131 point 8).

The host commands for one organisation's own webhooks: the registrations at its own addresses
(``/webhooks/webex/{organisation}`` and ``/webhooks/contact-center/webex_cc/{organisation}``),
listed with its own connections (``OrganisationWebhooks.side``) and stored as its report for its
*Koppelingen*. A reset deletes only what is stale for that scope: a registration at another
organisation's address or the installation's is another address and never touched, also when
the organisations share a platform tenant. The portal registers and checks, but never deletes;
cleaning up stays here, as for the installation (``webhooks-reset``).
"""

import argparse
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.clock import SystemClock
from app.adapters.db.reports import ReportStore
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.organisation_webhooks import OrganisationWebhooks
from app.adapters.registrations import format_listing
from app.adapters.webhook_checks import WebhookSide, check_registrations, reset_stale
from app.domain.authorization import Scope
from app.domain.trial_account import TrialAccountOf
from app.domain.webex_connection import meeting_hosts

NO_KEY = "No settings key: organisations have no connections of their own; nothing to do.\n"
"""Without the settings key no organisation has a connection of its own."""


@dataclass(frozen=True)
class _Scope:
    """One organisation's webhook scope, as the commands use it."""

    side: WebhookSide
    hosts: tuple[str, ...]
    reports: ReportStore


async def _scope(
    engine: AsyncEngine,
    webhooks: OrganisationWebhooks | None,
    slug: str,
    account_of: TrialAccountOf,
) -> _Scope | str:
    """Return the organisation's scope, or the line that says why there is none."""
    if webhooks is None:
        return NO_KEY
    async with SqlUnitOfWork(engine).read() as tx:
        organisation = await tx.get_organisation(slug)
        groups = (
            [s.group for s in await tx.list_groups(Scope(organisations=frozenset({slug})))]
            if organisation is not None
            else []
        )
    if organisation is None or organisation.id is None:
        return f"No organisation {slug!r}.\n"
    side = await webhooks.side(organisation.id, slug)
    if side is None:
        return f"{slug} has no Webex or contact-center connection of its own.\n"
    return _Scope(side, meeting_hosts(groups, account_of), ReportStore(engine))


async def organisation_webhooks_list(
    engine: AsyncEngine,
    webhooks: OrganisationWebhooks | None,
    slug: str,
    account_of: TrialAccountOf,
) -> tuple[str, bool]:
    """List the organisation's registrations; the verdict is whether all are in order."""
    scope = await _scope(engine, webhooks, slug, account_of)
    if isinstance(scope, str):
        return scope, False
    listing = await check_registrations(scope.side, scope.hosts, scope.reports, SystemClock().now())
    header = f"{slug}: compared with {scope.side.targets.webex_target}\n"
    return header + format_listing(listing), listing.in_order


async def organisation_webhooks_reset(
    engine: AsyncEngine,
    webhooks: OrganisationWebhooks | None,
    slug: str,
    account_of: TrialAccountOf,
    *,
    confirmed: bool,
) -> tuple[str, bool]:
    """Delete the organisation's stale registrations (a dry run unless ``confirmed``).

    Current, foreign and other addresses' registrations are never deleted. Registering anew is
    the portal's *Webhooks registreren*. The verdict is whether nothing was refused or failed.
    """
    scope = await _scope(engine, webhooks, slug, account_of)
    if isinstance(scope, str):
        return scope, False
    lines, ok = await reset_stale(
        scope.side, scope.hosts, scope.reports, SystemClock().now(), confirmed=confirmed
    )
    return f"{slug}: " + "".join(f"{line}\n" for line in lines), ok


async def organisation_command(
    engine: AsyncEngine,
    webhooks: OrganisationWebhooks | None,
    args: argparse.Namespace,
    account_of: TrialAccountOf,
) -> tuple[str, bool]:
    """Run ``webhooks-list`` or ``webhooks-reset`` for ``args.organisation``.

    ``app.cli`` builds the engine and the organisations' webhooks (``None`` without a settings
    key) from the settings, and ``account_of``, the trial accounts whose webhooks count too
    (ADR 0164). ``--reregister`` is the installation's: an organisation registers
    anew in the portal.
    """
    if args.command == "webhooks-list":
        return await organisation_webhooks_list(engine, webhooks, args.organisation, account_of)
    if args.reregister:
        return "--reregister is for the installation; use Register webhooks in the portal.\n", False
    return await organisation_webhooks_reset(
        engine, webhooks, args.organisation, account_of, confirmed=args.yes
    )
