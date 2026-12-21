"""The three states of ADR 0139 for the end-to-end suite: no host, a failed check, a working chain.

Written next to the closure examples (``seed-closures``) for ``e2e/tests/chain-gate.spec.ts``,
outside production only. It makes an organisation of its own with three groups:

    keten-zonder-host   no Webex host: no chain to hold, takes bookings as before
    keten-mislukt       a host and a fresh check that failed: the page offers no times
    keten-werkt         a host, a fresh check that passed, a provider and a worker: bookable

The working chain needs a provider and a worker, and the one-container end-to-end stack has
neither. The provider is the organisation's own stored Webex connection (dummy values, never
used: no job runs), so no other team of that stack gets one and the journey spec still sees
"no Webex". The worker is a heartbeat in the future, written only when no worker ever wrote one;
a real worker overwrites it at its next round.
"""

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.seed import seed_group, seeded_group
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.integrations import webex_connections
from app.config import Settings
from app.domain.checks import CheckArea, CheckStatus, Finding, GroupCheck
from app.domain.webex_connection import WebexConnectionChange
from app.domain.worker_check import WorkerHeartbeat

GATE_ORGANISATION = "keten"
GATE_ORGANISATION_NAME = "Keten-acme"
NO_HOST_SLUG = "keten-zonder-host"
FAILED_SLUG = "keten-mislukt"
WORKING_SLUG = "keten-werkt"
GATE_HOST = "ketenhost@example.org"
"""A made-up host address; the e2e stack never reaches Webex."""
DUMMY_APP = "e2e-service-app"
"""The made-up Service App of the organisation's own connection: only its being complete counts."""
HEARTBEAT_AHEAD = timedelta(days=30)
"""How far ahead the stand-in heartbeat lies: the stack runs no worker to renew it."""


async def seed_chain_gate(engine: AsyncEngine, settings: Settings, now: datetime) -> list[str]:
    """Create the three groups and their state; return their page paths, in the order above.

    Without a settings key no connection can be sealed: the working group then stays closed
    (no provider), and the seed says nothing more about it.
    """
    for slug, name, host in (
        (NO_HOST_SLUG, "Keten: zonder host", None),
        (FAILED_SLUG, "Keten: controle mislukt", GATE_HOST),
        (WORKING_SLUG, "Keten: werkende keten", GATE_HOST),
    ):
        await seed_group(
            engine, GATE_ORGANISATION, GATE_ORGANISATION_NAME, slug, name, video_host=host
        )
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        failed = await seeded_group(tx, FAILED_SLUG)
        working = await seeded_group(tx, WORKING_SLUG)
    # The provider first: a failure here leaves groups without a check, which no page treats as
    # a working chain, and a rerun finishes the seed (every step skips what exists).
    connections = webex_connections(engine, settings)
    if connections is not None:
        await connections.save(
            working.organisation_id,
            WebexConnectionChange(DUMMY_APP, None, "e2e-client-secret", "e2e-refresh-token"),
            now,
        )
    async with uow.locked() as tx:
        for group, finding in (
            (failed, Finding(CheckArea.WEBEX, "webex.host.not_found", CheckStatus.FAIL)),
            (working, Finding(CheckArea.WEBEX, "webex.host.ok", CheckStatus.OK)),
        ):
            await tx.save_group_check(GroupCheck(group.id, now, (finding,)))
        if await tx.get_worker_heartbeat() is None:
            await tx.save_worker_heartbeat(
                WorkerHeartbeat(now + HEARTBEAT_AHEAD, settings.app_version, ("create_video_room",))
            )
    return [f"/g/{slug}" for slug in (NO_HOST_SLUG, FAILED_SLUG, WORKING_SLUG)]
