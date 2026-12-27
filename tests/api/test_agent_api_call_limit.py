"""Every call of the machine API counts against its limit, refused calls too (ADR 0023 point 6).

The count is taken in ``RequireScope``, before the scope decision, so a refusal costs the client
as much as an answer; a call that did not authenticate is counted by its address.
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import AuditEventRow
from app.config import Settings
from app.domain.authorization import GRANTABLE_API_SCOPES
from tests.support.agent_api import BASE, OPEN_ROUTES, Agent, agent_api, switched_on
from tests.support.routes import all_routes

LIMIT = 3
DAYS = {"from": "2026-01-05", "to": "2026-01-06"}
FOREIGN = f"{BASE}/groups/andere-team/availability"
"""A team of another organisation than the client's."""
OWN = f"{BASE}/groups/demo/availability"
WXCC_EGRESS = "198.51.100.0/24"


@pytest.fixture
async def limited(settings: Settings, database_url: str) -> AsyncIterator[Agent]:
    """The machine API with a limit of ``LIMIT`` calls a minute."""
    on = switched_on(
        settings,
        database_url,
        rate_limit_enabled=True,
        rate_limit_agent_calls=f"{LIMIT}/minute",
    )
    async for agent in agent_api(on, enabled=True):
        yield agent


async def _statuses(agent: Agent, url: str, headers: dict[str, str], calls: int) -> list[int]:
    """Return the status of ``calls`` calls of ``url`` in a row."""
    return [
        (await agent.client.get(url, params=DAYS, headers=headers)).status_code
        for _ in range(calls)
    ]


async def _denials(agent: Agent, action: str) -> int:
    """Return how many refusals of ``action`` the audit log holds."""
    async with AsyncSession(agent.app.state.engine) as session:
        rows = await session.scalars(
            select(AuditEventRow).where(
                AuditEventRow.action == action, AuditEventRow.outcome == "denied"
            )
        )
        return len(list(rows))


@pytest.mark.parametrize(
    ("client", "url", "action"),
    [
        pytest.param({}, FOREIGN, "availability:read", id="a foreign team"),
        pytest.param({"groups": ["other"]}, OWN, "availability:read", id="own team out of reach"),
        pytest.param({}, f"{BASE}/groups/demo/readiness", "readiness:read", id="missing scope"),
        pytest.param({}, f"{BASE}/configuration", "configuration:transfer", id="global scope"),
        pytest.param({}, f"{BASE}/reports/usage", "reports:read", id="the usage API"),
    ],
)
async def test_refused_calls_end_in_429_and_stop_writing_audit_events(
    limited: Agent, client: dict[str, object], url: str, action: str
) -> None:
    await limited.add_team("other")
    headers = await limited.bearer(await limited.register(**client))

    statuses = await _statuses(limited, url, headers, LIMIT + 3)

    assert set(statuses[:LIMIT]) <= {403, 404}
    assert statuses[LIMIT:] == [429, 429, 429]
    assert await _denials(limited, action) == LIMIT


async def test_refused_calls_on_different_teams_share_one_count(limited: Agent) -> None:
    headers = await limited.bearer(await limited.register())
    urls = [f"{BASE}/groups/nope-{n}/availability" for n in range(LIMIT)]

    tried = [(await _statuses(limited, url, headers, 1))[0] for url in urls]

    assert tried == [404] * LIMIT
    assert await _statuses(limited, FOREIGN, headers, 1) == [429]
    assert await _denials(limited, "availability:read") == 0


async def test_a_malformed_call_counts_too(limited: Agent) -> None:
    headers = await limited.bearer(await limited.register())

    answers = [
        (await limited.client.get(OWN, params={"from": "x"}, headers=headers)).status_code
        for _ in range(LIMIT + 1)
    ]

    assert answers == [422] * LIMIT + [429]


async def test_no_route_answers_a_client_over_the_limit(limited: Agent) -> None:
    # The routes carry no limit of their own for this: ``RequireScope`` holds it for all of them.
    scopes = [scope.value for scope in GRANTABLE_API_SCOPES]
    headers = await limited.bearer(await limited.register(scopes=scopes))
    await _statuses(limited, f"{BASE}/me", headers, LIMIT)
    mounted = next(r for r in limited.app.routes if getattr(r, "path", None) == BASE)
    routes = [
        (method, route.path.format(slug="demo", request_id="chr_x", organisation="demo"))
        for route in all_routes(mounted.app.routes)  # type: ignore[attr-defined]
        if route.path not in OPEN_ROUTES
        for method in sorted(route.methods)
    ]

    answers = {
        f"{method} {path}": (
            await limited.client.request(method, f"{BASE}{path}", params=DAYS, headers=headers)
        ).status_code
        for method, path in routes
    }

    assert "GET /change-requests/chr_x" in answers
    assert "GET /groups/demo/readiness" in answers
    assert "PUT /organisations/demo/administrator" in answers
    assert answers == dict.fromkeys(answers, 429)


async def test_an_answered_call_counts_once(limited: Agent) -> None:
    headers = await limited.bearer(await limited.register())

    assert await _statuses(limited, OWN, headers, LIMIT + 1) == [200] * LIMIT + [429]


async def test_one_client_over_the_limit_does_not_stop_another(limited: Agent) -> None:
    noisy = await limited.bearer(await limited.register())
    quiet = await limited.bearer(await limited.register(name="Other bot"))

    await _statuses(limited, FOREIGN, noisy, LIMIT + 1)

    assert await _statuses(limited, OWN, quiet, 1) == [200]


@pytest.mark.parametrize("authorization", [None, "Bearer opa_guessed"])
async def test_calls_without_a_valid_token_are_limited_per_address(
    limited: Agent, authorization: str | None
) -> None:
    valid = await limited.bearer(await limited.register())
    headers = {"authorization": authorization} if authorization else {}

    statuses = await _statuses(limited, f"{BASE}/me", headers, LIMIT + 1)

    assert statuses == [401] * LIMIT + [429]
    # A client behind the same address keeps its own budget: guesses never use it up.
    assert await _statuses(limited, f"{BASE}/me", valid, 1) == [200]


async def test_a_token_from_another_network_stops_writing_audit_events(limited: Agent) -> None:
    issued = await limited.register(networks=[WXCC_EGRESS])
    token = await limited.service.issue_token(
        issued.client.client_id, issued.secret, None, "198.51.100.7"
    )
    headers = {"authorization": f"Bearer {token.access_token}"}

    statuses = await _statuses(limited, f"{BASE}/me", headers, LIMIT + 2)

    assert statuses == [401] * LIMIT + [429, 429]
    # The first call revokes the token (ADR 0158); after that it is unknown, which is not audited.
    assert await _denials(limited, "api.call") == 1


async def test_an_over_limit_call_answers_as_every_429_of_the_api(limited: Agent) -> None:
    headers = await limited.bearer(await limited.register())
    await _statuses(limited, FOREIGN, headers, LIMIT)

    over = await limited.client.get(FOREIGN, params=DAYS, headers=headers)

    assert (over.status_code, over.json()) == (429, {"error": "rate_limited"})
    assert over.headers["retry-after"] == "60"
    assert await _denials(limited, "request.rate_limited") == 1
