"""The machine API answers carry no personal data and no other tenant (WP-B2, ASVS V8).

Bookings whose personal-data fields hold unique markers (the same as the admin sweep) are
stored in the groups of two organisations. Every route of the agent API (ADR 0023) is then
called by a client of each organisation: an answer may name its own groups only and never a
marker, and the configuration package (ADR 0089 point 7), an installation export for a client
with the scope ``configuration:transfer``, holds no booking, no token and no secret of a client.

The routes are discovered from the mounted application: a route that addresses a group, or
any route missing from ``SWEPT``, fails the registry test until it is added here.
"""

from dataclasses import replace

import pytest
from fastapi.routing import APIRoute

from app.adapters.db.uow import SqlUnitOfWork
from app.config import Settings
from app.domain.api_clients import OPERATIONS_CLIENT_ID, IssuedSecret, new_secret
from app.domain.change_request_service import ChangeRequestService
from app.domain.operations_client import Declaration, OperationsClient
from app.domain.services import BookingService, ContactInput
from tests.support.agent_api import BASE, OPEN_ROUTES, TRANSFER, Agent, agent_api
from tests.support.configuration_fixtures import PASSPHRASE
from tests.support.domain import SLOT_0900, book_confirmed
from tests.support.privacy_sweep import MARKERS
from tests.support.routes import all_routes, scoped_routes

OTHER = "andere-team"
WINDOW = {"from": "2026-01-05", "to": "2026-01-06"}
SWEPT = frozenset(
    {
        "GET /me",
        "GET /groups",
        "GET /groups/{slug}/availability",
        "GET /groups/{slug}/readiness",
        "GET /reports/usage",
        "GET /configuration",
        "POST /configuration/plan",
        "POST /configuration/apply",
        "PUT /configuration",
        "POST /groups/{slug}/change-requests",
        "GET /change-requests/{request_id}",
        "GET /installation",
        "GET /organisations/{organisation}",
        "PUT /organisations/{organisation}",
        "PUT /organisations/{organisation}/administrator",
    }
)
"""Every route of the agent API except the open ones (token, docs); a new one is added here."""


def _participant(number: int) -> ContactInput:
    return ContactInput(
        first_name=MARKERS["first_name"],
        last_name=MARKERS["last_name"],
        email=f"{MARKERS['email']}-{number}@example.org",
        phone="06 2468 1357",
    )


@pytest.fixture
async def booked(agent: Agent) -> Agent:
    """The agent API with one marker booking in the group of each organisation."""
    service: BookingService = agent.app.state.booking_service
    for number, slug in enumerate(("demo", OTHER)):
        await book_confirmed(
            service, group_slug=slug, start=SLOT_0900, contact=_participant(number), locale="nl"
        )
    return agent


def _markers_in(text: str) -> set[str]:
    return {marker for marker in MARKERS.values() if marker in text}


def _routes(agent: Agent) -> list[APIRoute]:
    mounted = next(r for r in agent.app.routes if getattr(r, "path", None) == BASE)
    return all_routes(mounted.app.routes)  # type: ignore[attr-defined]


def test_every_route_of_the_agent_api_is_swept_and_only_one_addresses_a_group(agent: Agent) -> None:
    routes = _routes(agent)

    keys = {f"{m} {r.path}" for r in routes if r.path not in OPEN_ROUTES for m in r.methods}
    assert keys == SWEPT, "a new agent API route: sweep it in this file"
    # The usage API has a `group` query that only narrows within the grant (tested in
    # test_agent_api_usage.py: a foreign group is group_not_found). A change request names its
    # group in the path, checked by the same RequireScope as the availability; so is the
    # readiness of a group (ADR 0139). The organisation routes belong to the operations client,
    # whose scope is global (ADR 0159); no other client gets past their RequireScope.
    assert set(scoped_routes(routes)) == {
        "GET /groups/{slug}/availability",
        "GET /groups/{slug}/readiness",
        "GET /reports/usage",
        "POST /groups/{slug}/change-requests",
        "GET /organisations/{organisation}",
        "PUT /organisations/{organisation}",
        "PUT /organisations/{organisation}/administrator",
    }


@pytest.mark.parametrize(
    ("organisation", "groups", "own", "other"),
    [("demo", [], "demo", OTHER), ("andere", [OTHER], OTHER, "demo")],
)
async def test_the_answers_hold_no_marker_and_only_the_clients_own_groups(
    booked: Agent, organisation: str, groups: list[str], own: str, other: str
) -> None:
    issued = await booked.register(organisation=organisation, groups=groups)
    headers = await booked.bearer(issued)

    me = await booked.client.get(f"{BASE}/me", headers=headers)
    listing = await booked.client.get(f"{BASE}/groups", headers=headers)
    mine = await booked.client.get(
        f"{BASE}/groups/{own}/availability", params=WINDOW, headers=headers
    )
    theirs = await booked.client.get(
        f"{BASE}/groups/{other}/availability", params=WINDOW, headers=headers
    )

    assert [r.status_code for r in (me, listing, mine)] == [200, 200, 200]
    assert mine.json()["slots"], "no slot: the sweep would prove nothing"
    assert [g["slug"] for g in listing.json()] == [own]
    assert (theirs.status_code, theirs.json()) == (404, {"error": "group_not_found"})
    for response in (me, listing, mine, theirs):
        assert _markers_in(response.text) == set(), "personal data in a machine API answer"
    for response in (me, listing, mine):
        assert other not in response.text, "the other tenant in an answer"


async def test_the_configuration_document_holds_no_booking_no_token_and_no_client_secret(
    booked: Agent,
) -> None:
    issued = await booked.register(organisation="andere", groups=[OTHER], **TRANSFER)
    token = await booked.bearer(issued)

    for passphrase in (None, PASSPHRASE):
        headers = {**token, **({"x-passphrase": passphrase} if passphrase else {})}
        exported = await booked.client.get(f"{BASE}/configuration", headers=headers)

        assert exported.status_code == 200, exported.text
        document = exported.content
        assert _markers_in(document.decode()) == set(), "personal data in the document"
        bearer = token["authorization"].removeprefix("Bearer ")
        for secret in (issued.secret, bearer, PASSPHRASE):
            assert secret.encode() not in document, "a credential in clear text in the document"
        assert issued.client.client_id.encode() in document, "the client itself is configuration"


@pytest.mark.parametrize("fmt", ["json", "csv", "ndjson"])
async def test_the_usage_answers_hold_no_marker_in_any_format(booked: Agent, fmt: str) -> None:
    issued = await booked.register(scopes=["reports:read"])
    headers = await booked.bearer(issued)

    response = await booked.client.get(
        f"{BASE}/reports/usage", params={**WINDOW, "format": fmt}, headers=headers
    )

    assert response.status_code == 200, response.text
    assert _markers_in(response.text) == set(), "personal data in a usage answer"


async def test_a_readiness_answer_holds_no_marker_and_not_another_tenant(booked: Agent) -> None:
    uow = SqlUnitOfWork(booked.app.state.engine)
    async with uow.locked() as tx:  # a group with a host has a chain, so there is something to say
        demo = await tx.get_group("demo")
        assert demo is not None
        await tx.save_group(replace(demo, video_host_email="host@example.org"))
    issued = await booked.register(scopes=["readiness:read"])
    headers = await booked.bearer(issued)

    own = await booked.client.get(f"{BASE}/groups/demo/readiness", headers=headers)
    theirs = await booked.client.get(f"{BASE}/groups/{OTHER}/readiness", headers=headers)

    assert own.status_code == 200, own.text
    assert own.json()["reasons"], "no reason: the sweep would prove nothing"
    assert (theirs.status_code, theirs.json()) == (404, {"error": "group_not_found"})
    for response in (own, theirs):
        assert _markers_in(response.text) == set(), "personal data in a readiness answer"
    assert OTHER not in own.text, "the other tenant in an answer"


async def test_a_change_request_answer_holds_no_marker_matched_or_not(
    settings: Settings, database_url: str
) -> None:
    on = settings.model_copy(
        update={
            "database_url": database_url,
            "agent_api_enabled": True,
            "agent_change_requests_enabled": True,
        }
    )
    async for running in agent_api(on, enabled=True):
        service: BookingService = running.app.state.booking_service
        receipt = await book_confirmed(
            service, group_slug="demo", start=SLOT_0900, contact=_participant(9), locale="nl"
        )
        changes: ChangeRequestService = running.app.state.change_request_service
        details = await service.find(receipt.management_token)
        code = changes.code(receipt.booking, details.group.organisation_id)
        assert code is not None
        headers = await running.bearer(await running.register(scopes=["bookings:request_change"]))

        answers = []
        for tried in (code, "0000 0000"):
            asked = await running.client.post(
                f"{BASE}/groups/demo/change-requests",
                json={"action": "cancel", "phone": "06 2468 1357", "code": tried},
                headers=headers,
            )
            status = await running.client.get(
                f"{BASE}/change-requests/{asked.json()['id']}", headers=headers
            )
            answers += [asked, status]

        assert [a.status_code for a in answers] == [202, 200, 202, 200]
        for answer in answers:
            assert _markers_in(answer.text) == set(), "personal data in a change request answer"
            assert code.replace(" ", "") not in answer.text.replace(" ", "")


async def test_the_operations_client_gets_no_marker_from_an_organisation_with_bookings(
    booked: Agent,
) -> None:
    """ADR 0159: what who runs the installation can call, on an organisation that is in use."""
    declared = Declaration(new_secret(), ("127.0.0.0/8",))
    uow = SqlUnitOfWork(booked.app.state.engine)
    await OperationsClient(uow, booked.app.state.clock).declare(declared)
    async with uow.read() as tx:
        client = await tx.get_api_client(OPERATIONS_CLIENT_ID)
        demo = await tx.get_organisation("demo")
    assert client is not None
    assert demo is not None
    headers = await booked.bearer(IssuedSecret(client, declared.secret))
    url = f"{BASE}/organisations/demo"
    person = {"first_name": "A", "last_name": "B", "email": "a@example.test"}
    same = {"name": demo.name, "default_locale": demo.default_locale}

    answers = [
        await booked.client.get(f"{BASE}/installation", headers=headers),
        await booked.client.get(url, headers=headers),
        await booked.client.put(url, headers=headers, json=same),
        await booked.client.put(f"{url}/administrator", headers=headers, json=person),
    ]

    # No bundled identity provider here: the invitation ends before any account is read.
    assert [r.status_code for r in answers] == [200, 200, 200, 503]
    for response in answers:
        assert _markers_in(response.text) == set(), "personal data in a machine API answer"
