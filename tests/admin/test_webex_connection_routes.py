"""The organisation's own Webex connection on its *Koppelingen* (ADR 0131 points 1, 2, 10)."""

from dataclasses import replace

import httpx
from sqlalchemy import select, update

from app.adapters.db.models import GroupRow, OrganisationRow
from app.adapters.organisation_dispatch import ServiceAppTarget
from app.domain.contact_center import ContactCenterKind
from tests.fakes.clock import FixedClock
from tests.fakes.tokens import webex_tokens
from tests.support.admin_site import ORG_ADMIN, SAME_ORIGIN, SUPER, Site, audit_rows
from tests.support.contact_center_site import FORM, PAGE, _registrar
from tests.support.domain import NOW

WEBEX = {
    "wx_client_id": "Webex-client",
    "wx_client_secret": "webex-secret-value",
    "wx_refresh_token": "webex-refresh-value",
    "wx_api_base_url": "",
}


async def _save(site: Site, **fields: str) -> httpx.Response:
    return await site.client.post(f"{PAGE}/webex", data=WEBEX | fields, headers=SAME_ORIGIN)


async def test_the_superuser_saves_the_connection_and_never_sees_its_secrets(site: Site) -> None:
    await site.login_as(SUPER)
    before = (await site.client.get(PAGE)).text
    assert 'id="webex"' in before
    assert 'href="#webex"' in before  # the first step of the test list

    saved = await _save(site)

    assert saved.status_code == 303
    assert saved.headers["location"].endswith("done=saved#webex")
    page = (await site.client.get(PAGE)).text
    assert "Webex-client" in page
    assert "webex-secret-value" not in page
    assert "webex-refresh-value" not in page
    assert "Eigen verbinding" in page
    assert f'action="{PAGE}/webex/check"' in page
    assert ("sub-super", "demo", "webex_connection.save,client_secret,refresh_token") in [
        (actor, organisation, detail)
        for actor, _, _, _, organisation, detail in await audit_rows(site)
    ]


async def test_a_refused_field_is_shown_at_its_input(site: Site) -> None:
    await site.login_as(SUPER)

    refused = await _save(site, wx_api_base_url="http://webexapis.com")

    assert refused.status_code == 422
    assert 'aria-describedby="wx_api_base_url' in refused.text
    assert "webex-secret-value" not in refused.text


async def test_another_service_app_needs_its_secrets_typed_again(site: Site) -> None:
    await site.login_as(SUPER)
    await _save(site)

    refused = await _save(
        site, wx_client_secret="", wx_refresh_token="", wx_api_base_url="https://webex.voorbeeld.nl"
    )

    assert refused.status_code == 422
    assert 'aria-describedby="wx_client_secret' in refused.text


async def test_a_contact_center_signed_in_takes_the_webex_client_and_a_new_one_rotates(
    site: Site,
) -> None:
    """A new Service App on the Webex card is another tenant for the contact center (CC-4d)."""
    _registrar(site)
    await site.login_as(SUPER)
    await _save(site)
    form = {k: v for k, v in FORM.items() if k in ("cc_kind", "cc_api_base_url")}
    await site.client.post(f"{PAGE}/contact-center", data=form, headers=SAME_ORIGIN)
    connections = site.app.state.contact_center_connections
    first = await connections.webhook_secret(1, ContactCenterKind.WEBEX_CC)
    stored = await connections.get(1)
    assert stored is not None
    assert stored.client_id == "Webex-client"

    await _save(site, wx_client_id="Other-client", wx_client_secret="s2", wx_refresh_token="r2")
    await site.client.post(f"{PAGE}/contact-center", data=form, headers=SAME_ORIGIN)

    assert await connections.webhook_secret(1, ContactCenterKind.WEBEX_CC) != first


async def test_a_contact_center_signed_in_by_webex_asks_no_oauth_fields(site: Site) -> None:
    _registrar(site)
    await site.login_as(SUPER)
    await _save(site)

    page = (await site.client.get(PAGE)).text
    saved = await site.client.post(
        f"{PAGE}/contact-center",
        data={k: v for k, v in FORM.items() if k in ("cc_kind", "cc_api_base_url")},
        headers=SAME_ORIGIN,
    )

    assert 'name="cc_client_id"' not in page
    assert 'name="cc_client_secret"' not in page
    assert 'id="cc-signed-in"' in page
    assert saved.status_code == 303
    assert "done=contact_center_registered" in saved.headers["location"]


async def test_the_check_runs_with_the_organisations_own_tokens(site: Site) -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": []})

    tokens, http = webex_tokens(answer, FixedClock(NOW))

    async def own(organisation_id: int) -> ServiceAppTarget | None:
        return (
            ServiceAppTarget(tokens, "https://webexapis.com/v1", None)
            if organisation_id == 1
            else None
        )

    state = site.app.state
    state.integrations = replace(state.integrations, organisation_check=own)
    state.http = http
    state.provider_http = http
    await site.login_as(SUPER)
    await _save(site)

    checked = await site.client.post(f"{PAGE}/webex/check", headers=SAME_ORIGIN)

    assert checked.status_code == 303
    assert checked.headers["location"].endswith("done=checked#webex")
    assert seen  # the probes went to the organisation's Webex, with its token
    page = (await site.client.get(PAGE)).text
    assert "Laatst gecontroleerd op" in page
    assert ("integration.service_app_check", "demo") in [
        (action, organisation) for _, action, _, _, organisation, _ in await audit_rows(site)
    ]


async def test_without_the_secrets_the_check_does_not_run(site: Site) -> None:
    await site.login_as(SUPER)

    checked = await site.client.post(f"{PAGE}/webex/check", headers=SAME_ORIGIN)

    assert checked.headers["location"].endswith("done=webex_not_ready#webex")


async def test_removing_falls_back_to_the_installation(site: Site) -> None:
    await site.login_as(SUPER)
    await _save(site)

    removed = await site.client.post(f"{PAGE}/webex/delete", headers=SAME_ORIGIN)

    assert removed.headers["location"].endswith("done=removed#webex")
    page = (await site.client.get(PAGE)).text
    assert "Webex-client" not in page
    assert f'action="{PAGE}/webex/delete"' not in page


async def test_an_organisation_admin_may_not_touch_it(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    for path in ("/webex", "/webex/check", "/webex/delete"):
        response = await site.client.post(f"{PAGE}{path}", data=WEBEX, headers=SAME_ORIGIN)
        assert response.status_code == 403


async def test_the_card_lists_the_groups_whose_meetings_use_the_connection(site: Site) -> None:
    """ADR 0131 step 3: once complete, the organisation's groups with video are named."""
    engine = site.app.state.engine
    async with engine.begin() as conn:
        await conn.execute(update(GroupRow).values(video_host_email="host@voorbeeld.nl"))
        slugs = (
            await conn.execute(
                select(GroupRow.slug)
                .join(OrganisationRow, OrganisationRow.id == GroupRow.organisation_id)
                .where(OrganisationRow.slug == "demo", GroupRow.archived_at.is_(None))
            )
        ).scalars()
        expected = sorted(slugs)
    await site.login_as(SUPER)
    before = (await site.client.get(PAGE)).text

    await _save(site)
    after = (await site.client.get(PAGE)).text

    assert expected
    assert '/settings">Vergaderingen van' not in before  # not complete: the installation's
    for slug in expected:
        assert f'href="/admin/groups/{slug}/settings">Vergaderingen van' in after
    assert 'id="webex-elsewhere"' not in after  # no upcoming meeting made elsewhere
