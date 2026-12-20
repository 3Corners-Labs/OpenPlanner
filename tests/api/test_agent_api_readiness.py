"""Whether a group can take video appointments, read through the machine API (ADR 0139)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.adapters.db.uow import SqlUnitOfWork
from app.api.agent.schemas import ReadinessResponse
from app.config import Settings
from app.domain.call_service import CallService
from app.domain.checks import CheckArea, CheckStatus, Finding, GroupCheck
from app.domain.worker_check import WorkerHeartbeat
from tests.support.agent_api import BASE, Agent, agent_api
from tests.support.domain import NOW

READ = {"scopes": ["readiness:read"]}
GROUP = "demo"
URL = f"{BASE}/groups/{GROUP}/readiness"
HOST_DOWN = Finding(
    CheckArea.WEBEX,
    "webex.host.not_found",
    CheckStatus.FAIL,
    (("host", "secret-host@example.org"),),
)
HOST_OK = Finding(CheckArea.WEBEX, "webex.host.ok", CheckStatus.OK)


def _with_a_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the demo app make meetings; ``CallService.can_make_meetings`` has its own test."""

    async def provider(self: CallService, group: object) -> bool:
        return True

    monkeypatch.setattr(CallService, "can_make_meetings", provider)


async def _headers(agent: Agent) -> dict[str, str]:
    return await agent.bearer(await agent.register(**READ))


async def _store(agent: Agent, check: GroupCheck | None = None, *, worker: bool = False) -> None:
    """Give the demo group a Webex host, and store its check and the worker's heartbeat."""
    uow = SqlUnitOfWork(agent.app.state.engine)
    async with uow.locked() as tx:
        group = await tx.get_group(GROUP)
        assert group is not None
        await tx.save_group(replace(group, video_host_email="host@example.org"))
        if check is not None:
            await tx.save_group_check(GroupCheck(group.id, check.checked_at, check.findings))
        if worker:
            version = agent.app.state.settings.app_version
            await tx.save_worker_heartbeat(WorkerHeartbeat(NOW, version, ("create_video_room",)))


async def test_a_group_that_cannot_make_a_meeting_is_not_ready(agent: Agent) -> None:
    await _store(agent)

    response = await agent.client.get(URL, headers=await _headers(agent))

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["group"] == GROUP
    assert body["verdict"] == "not_ready"
    codes = [reason["code"] for reason in body["reasons"]]
    assert codes[0] == "no_provider"
    assert "check_never_run" in codes
    assert (body["checked_at"], body["check_age_minutes"]) == (None, None)


async def test_a_group_without_a_host_is_not_applicable(agent: Agent) -> None:
    response = await agent.client.get(URL, headers=await _headers(agent))

    assert response.json()["verdict"] == "not_applicable"
    assert response.json()["reasons"] == []


async def test_a_group_with_a_provider_a_check_and_a_worker_is_ready(
    agent: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_a_provider(monkeypatch)
    await _store(agent, GroupCheck(0, NOW - timedelta(hours=1), (HOST_OK,)), worker=True)

    response = await agent.client.get(URL, headers=await _headers(agent))

    body = response.json()
    assert (body["verdict"], body["reasons"]) == ("ready", [])
    assert body["check_age_minutes"] == 60


async def test_a_failed_link_is_named_by_code_and_never_by_its_names(
    agent: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_a_provider(monkeypatch)
    await _store(agent, GroupCheck(0, NOW, (HOST_DOWN,)), worker=True)

    response = await agent.client.get(URL, headers=await _headers(agent))

    assert response.json()["verdict"] == "not_ready"
    assert response.json()["reasons"] == [
        {"code": "webex.host.not_found", "area": "webex", "status": "fail"}
    ]
    assert "secret-host" not in response.text


async def test_a_client_without_the_scope_is_refused(agent: Agent) -> None:
    headers = await agent.bearer(await agent.register())

    response = await agent.client.get(URL, headers=headers)

    assert response.status_code == 403
    assert response.json() == {"error": "insufficient_scope"}


async def test_a_client_narrowed_to_another_group_is_refused(agent: Agent) -> None:
    uow = SqlUnitOfWork(agent.app.state.engine)
    async with uow.locked() as tx:
        demo = await tx.get_group(GROUP)
        assert demo is not None
        await tx.add_group(replace(demo, id=0, slug="other", name="Other"))
    headers = await agent.bearer(await agent.register(groups=["other"], **READ))

    response = await agent.client.get(URL, headers=headers)

    assert response.status_code == 403


async def test_without_a_token_there_is_no_answer(agent: Agent) -> None:
    assert (await agent.client.get(URL)).status_code == 401


async def test_an_unknown_group_is_not_found(agent: Agent) -> None:
    response = await agent.client.get(
        f"{BASE}/groups/does-not-exist/readiness", headers=await _headers(agent)
    )

    assert response.status_code == 404
    assert response.json() == {"error": "group_not_found"}


async def test_calls_are_limited_per_client(settings: Settings, database_url: str) -> None:
    limited = settings.model_copy(
        update={
            "database_url": database_url,
            "agent_api_enabled": True,
            "rate_limit_enabled": True,
            "rate_limit_agent_calls": "2/minute",
        }
    )
    async for agent in agent_api(limited, enabled=True):
        headers = await _headers(agent)
        statuses = [(await agent.client.get(URL, headers=headers)).status_code for _ in range(3)]
        assert statuses == [200, 200, 429]


def test_the_contract_lists_the_values_the_docs_promise() -> None:
    schema = ReadinessResponse.model_json_schema()
    defs = schema["$defs"]

    assert defs["Verdict"]["enum"] == ["ready", "not_ready", "unverified", "not_applicable"]
    assert defs["CheckArea"]["enum"] == ["platform", "webex", "wxcc", "webhooks", "worker"]
    assert defs["CheckStatus"]["enum"] == ["ok", "skipped", "warn", "fail"]
