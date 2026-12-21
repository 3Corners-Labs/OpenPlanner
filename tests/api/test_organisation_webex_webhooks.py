"""An organisation's own address for its meetings, through the gate (ADR 0131 points 7 and 11).

``/webhooks/webex/{organisation}`` exists once the organisation's Webex connection has its
webhook secret; an event there is verified with that secret and looked up only among the
organisation's bookings whose meeting its own connection made. OpenPlanner's own test events
are recorded as tests, never as unknown work.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.webhook_selftest import Outcome, self_test
from app.adapters.webhooks import SELFTEST_PREFIX, WEBEX_INBOUND, event_body, sign_webex
from app.config import Settings
from app.domain.booking import MeetingRef
from app.domain.calls import CallState
from app.domain.scheduling import Organisation
from app.domain.services import BookingService
from app.domain.webex_connection import WebexConnection
from app.domain.webex_connection_service import WebexConnectionService
from app.domain.webhook_ledger import AddressKey, Delivered, LedgerView
from app.domain.webhook_secrets import WebhookSecrets
from app.main import create_app
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeWebexConnections
from tests.support.app_client import served
from tests.support.database import migrated_database
from tests.support.domain import NOW as BOOKED_AT
from tests.support.domain import TEST_TOKEN_KEY, book
from tests.support.seed_rows import seed_group
from tests.support.webhooks import NOW

ORG = "org-balie"
ADDRESS = f"/webhooks/webex/{ORG}"
SECRET = "organisation-webhook-secret-0123"  # noqa: S105 - test value


@dataclass
class Site:
    app: Any
    client: httpx.AsyncClient
    engine: AsyncEngine
    connections: FakeWebexConnections
    booking_id: int
    organisation_id: int

    async def post(self, path: str, meeting: str, secret: str = SECRET) -> int:
        body = event_body({"resource": "meetings", "event": "started", "data": {"id": meeting}})
        response = await self.client.post(path, content=body, headers=sign_webex(body, secret))
        assert response.content == b""
        return response.status_code

    async def started(self) -> bool:
        async with SqlUnitOfWork(self.engine).read() as tx:
            status = await tx.get_call_status(self.booking_id)
        return status is not None and status.call is CallState.IN_PROGRESS

    def ledger(self) -> LedgerView | None:
        return self.app.state.webhook_ledger.view(AddressKey(WEBEX_INBOUND.source, ORG))


@pytest.fixture
def database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    return migrated_database(tmp_path, monkeypatch, "organisation-webex")


OWN = 0
"""``made_by`` for a meeting the organisation's own connection made."""
OTHER = -1
"""``made_by`` for a meeting another organisation's own connection made."""


@asynccontextmanager
async def _site(
    settings: Settings, database_url: str, *, made_by: int | None, secret: bool = True
) -> AsyncIterator[Site]:
    """The app with ``ORG``'s connection; the booking's meeting was made by ``made_by``."""
    app = create_app(settings.model_copy(update={"database_url": database_url}), FixedClock(NOW))
    async with served(app) as client:
        engine: AsyncEngine = app.state.engine
        await seed_group(engine)
        uow = SqlUnitOfWork(engine)
        receipt = await book(
            BookingService(uow, FixedClock(BOOKED_AT), TEST_TOKEN_KEY, treatment_buffer=0)
        )
        booking_id = receipt.booking.id or 0
        async with uow.locked() as tx:
            group = await tx.get_group_by_id(receipt.booking.group_id)
        assert group is not None
        organisation_id = group.organisation_id
        if made_by == OTHER:
            async with uow.locked() as tx:
                other = await tx.add_organisation(Organisation(0, "Andere", "andere"))
            made_by = other.id
        async with uow.locked() as tx:
            await tx.save_meeting(
                booking_id,
                MeetingRef("meeting-1", "https://site.webex.com/m/1"),
                connection=organisation_id if made_by == OWN else made_by,
            )
        connections = FakeWebexConnections()
        connections.connections[organisation_id] = WebexConnection("client", None, True, True)
        if secret:
            connections.secrets[organisation_id] = WebhookSecrets(SECRET, None, NOW)
        app.state.webex_connection_service = WebexConnectionService(
            uow, FixedClock(NOW), app.state.admin_service, connections
        )
        yield Site(app, client, engine, connections, booking_id, organisation_id)


async def test_an_event_of_a_meeting_its_own_connection_made_is_recorded(
    settings: Settings, database_url: str
) -> None:
    async with _site(settings, database_url, made_by=OWN) as site:
        status = await site.post(ADDRESS, "meeting-1")
        state = await site.started()
        ledger = site.ledger()

    assert (status, state) == (204, True)
    assert ledger is not None
    assert ledger.outcomes == {Delivered.ACCEPTED.value: 1}


@pytest.mark.parametrize("made_by", [None, OTHER], ids=["installation", "another_organisation"])
async def test_a_meeting_the_installation_or_another_organisation_made_is_unknown_work_there(
    settings: Settings, database_url: str, made_by: int | None
) -> None:
    async with _site(settings, database_url, made_by=made_by) as site:
        status = await site.post(ADDRESS, "meeting-1")
        state = await site.started()
        ledger = site.ledger()

    assert (status, state) == (204, False)
    assert ledger is not None
    assert ledger.outcomes == {Delivered.UNKNOWN_WORK.value: 1}


async def test_an_unknown_organisation_or_one_without_a_secret_has_no_address(
    settings: Settings, database_url: str
) -> None:
    async with _site(settings, database_url, made_by=OWN, secret=False) as site:
        without = await site.post(ADDRESS, "meeting-1")
        unknown = await site.post("/webhooks/webex/nobody", "meeting-1")
        state = await site.started()

    assert (without, unknown) == (404, 404)
    assert not state


async def test_the_installations_secret_or_another_one_is_refused(
    settings: Settings, database_url: str
) -> None:
    async with _site(settings, database_url, made_by=OWN) as site:
        wrong = await site.post(ADDRESS, "meeting-1", secret="another-secret-0123456789abcdef")
        state = await site.started()

    assert (wrong, state) == (401, False)


async def test_a_paused_address_answers_and_drops(settings: Settings, database_url: str) -> None:
    async with _site(settings, database_url, made_by=OWN) as site:
        stored = site.connections.connections[site.organisation_id]
        site.connections.connections[site.organisation_id] = WebexConnection(
            stored.client_id, None, True, True, inbound_enabled=False
        )
        status = await site.post(ADDRESS, "meeting-1")
        state = await site.started()

    assert (status, state) == (204, False)


async def test_a_signed_test_event_is_a_test_and_an_unsigned_one_a_refusal(
    settings: Settings, database_url: str
) -> None:
    async with _site(settings, database_url, made_by=OWN) as site:
        signed = await site.post(ADDRESS, f"{SELFTEST_PREFIX}0123")
        unsigned = await site.post(ADDRESS, f"{SELFTEST_PREFIX}0123", secret="x" * 32)
        ledger = site.ledger()

    assert (signed, unsigned) == (204, 401)
    assert ledger is not None
    assert ledger.outcomes == {Delivered.TEST.value: 1, "invalid_signature": 1}
    assert ledger.counted == 0


async def test_the_delivery_test_reaches_the_organisations_address(
    settings: Settings, database_url: str
) -> None:
    async with _site(settings, database_url, made_by=OWN) as site:
        results = await self_test(
            site.client,
            "http://testserver",
            webex_secret=SECRET,
            wxcc_secret=None,
            now=NOW,
            webex_path=ADDRESS,
        )

    assert [(r.address, r.signed, r.outcome) for r in results] == [
        (ADDRESS, True, Outcome.DELIVERED),
        (ADDRESS, False, Outcome.REFUSED),
    ]
    # The answer to a signed test event says which address the application saw (ADR 0124).
    assert [r.seen for r in results] == ["127.0.0.1", ""]


def test_the_body_of_a_test_names_no_meeting() -> None:
    """The prefix is what the gate reads; no real meeting id starts with it."""
    body = json.loads(event_body({"data": {"id": f"{SELFTEST_PREFIX}x"}}))

    assert body["data"]["id"].startswith(SELFTEST_PREFIX)
