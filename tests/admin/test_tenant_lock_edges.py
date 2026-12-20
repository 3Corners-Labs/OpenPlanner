"""The second lock at the admin edge (ADR 0138 point 6): narrowed after the decision, audited.

A probe route stands in for a page whose query lost its organisation filter: it reads
another organisation's group. The organisation admin of ``demo`` is refused as if the group
were not there, and the request leaves one ``tenancy.boundary`` security event in their name;
the superuser acts for the platform and reads it.
"""

import pytest
from fastapi import Depends
from fastapi.responses import PlainTextResponse

from app.admin.alerts import Member
from app.admin.authz import load_principal
from app.domain.audit import Category, Outcome
from app.domain.security_log import TENANT_BOUNDARY
from tests.support.admin_site import ORG_ADMIN, SUPER, Site, audit_log, site_uow

PROBE = "/admin/tenant-probe"


@pytest.fixture
async def probed(site: Site) -> Site:
    async def probe(_: Member) -> PlainTextResponse:
        async with site_uow(site).read() as tx:
            group = await tx.get_group("andere-team")  # the missed filter
        return PlainTextResponse(group.slug if group else "")

    site.app.add_api_route(PROBE, probe, methods=["GET"], dependencies=[Depends(load_principal)])
    return site


async def test_an_admin_is_held_to_their_organisations_and_the_refusal_is_audited(
    probed: Site,
) -> None:
    await probed.login_as(ORG_ADMIN)

    refused = await probed.client.get(PROBE)

    assert refused.status_code == 404
    [event] = [e for e in await audit_log(probed) if e.action == TENANT_BOUNDARY]
    assert (event.actor, event.outcome, event.category) == (
        "sub-org",
        Outcome.DENIED,
        Category.SECURITY,
    )
    assert event.detail.startswith("table:groups,operation:read,context:organisations")


async def test_the_superuser_acts_for_the_platform(probed: Site) -> None:
    await probed.login_as(SUPER)

    read = await probed.client.get(PROBE)

    assert (read.status_code, read.text) == (200, "andere-team")
    assert [e for e in await audit_log(probed) if e.action == TENANT_BOUNDARY] == []
