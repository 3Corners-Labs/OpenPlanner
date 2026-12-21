"""The second lock at the machine API edge (ADR 0138 point 6) and on the widget API.

A client acts for its one organisation: a route whose query lost its filter and reads another
organisation's group answers as not found, never with the group. On the widget API a refusal
reads as an unknown group.
"""

from typing import Annotated

import pytest
from fastapi import Depends, FastAPI
from starlette.routing import Mount

from app.adapters.db.uow import SqlUnitOfWork
from app.api.agent.auth import AgentContext, RequireScope
from app.domain.authorization import ApiScope
from app.domain.tenant_context import TenantContext, TenantGuard
from tests.support.agent_api import BASE, Agent

Read = Annotated[AgentContext, Depends(RequireScope(ApiScope.AVAILABILITY_READ))]


def _agent_app(app: FastAPI) -> FastAPI:
    return next(
        route.app
        for route in app.routes
        if isinstance(route, Mount) and route.path == BASE and isinstance(route.app, FastAPI)
    )


async def test_a_client_is_held_to_its_organisation(agent: Agent) -> None:
    uow = SqlUnitOfWork(agent.app.state.engine)

    async def probe(_: Read) -> dict[str, str]:
        async with uow.read() as tx:
            group = await tx.get_group("andere-team")  # the missed filter
        return {"group": group.slug if group else ""}

    _agent_app(agent.app).add_api_route("/tenant-probe", probe, methods=["GET"])
    headers = await agent.bearer(await agent.register())

    refused = await agent.client.get(f"{BASE}/tenant-probe", headers=headers)

    assert (refused.status_code, refused.json()) == (404, {"error": "not_found"})


async def test_a_refusal_on_the_widget_api_reads_as_an_unknown_group(
    agent: Agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refused(*_: object) -> None:
        raise TenantGuard(TenantContext.unbound()).refuse("groups", "read")

    monkeypatch.setattr(type(agent.app.state.embedding_service), "widget_group", refused)

    response = await agent.client.get("/api/v1/widget/demo/demo/")

    assert (response.status_code, response.json()) == (
        404,
        {"error": "group_not_found", "field": None},
    )
