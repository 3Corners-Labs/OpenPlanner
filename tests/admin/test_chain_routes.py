"""The page "How it fits together" of an organisation (ADR 0121 step 4d): content and scope."""

from app.domain.service_flows import DispatchKind
from tests.support.admin_site import (
    AGENT,
    GROUP_ADMIN,
    NO_ROLE,
    ORG_ADMIN,
    OUTSIDER,
    SUPER,
    Site,
)
from tests.support.flow_seed import add_flow
from tests.support.skill_seed import add_pool, add_skill

SKILLS = "/admin/organisations/demo/skills"
PAGE = f"{SKILLS}/chain"


async def test_a_flow_on_the_own_queue_is_shown_with_its_pool_and_nothing_open(site: Site) -> None:
    await site.login_as(SUPER)
    passport = await add_skill(site, "passport", "Paspoort", "Passport")
    pool = await add_pool(site, "Loket", (passport,))
    await add_flow(site, "advies", pool, required_skill_ids=frozenset({passport}))
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(PAGE)).text

    assert "Hoe het samenhangt" in page
    assert "<code>advies</code>" in page
    assert "Loket" in page
    assert "Paspoort" in page
    assert "Niets: het werk blijft in de eigen wachtrij" in page
    assert "Niets open" in page


async def test_a_contact_center_flow_names_the_skill_without_a_code_and_what_it_would_send(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    passport = await add_skill(site, "passport", "Paspoort", "Passport")
    pool = await add_pool(site, "Loket", (passport,))
    await add_flow(
        site,
        "advies",
        pool,
        required_skill_ids=frozenset({passport}),
        dispatch=DispatchKind.CONTACT_CENTER,
    )
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(PAGE)).text

    assert "Vaardigheid Paspoort heeft geen contact-center-code." in page
    assert '<code class="nowrap">openplannerSkills</code>: niet meegestuurd' in page
    assert '<code class="nowrap">openplannerInteraction</code>: <code>none</code>' in page
    assert "Routeringswaarde (openplannerGroup):" in page


async def test_what_no_flow_uses_is_listed_apart_without_calling_it_wrong(site: Site) -> None:
    await site.login_as(SUPER)
    await add_skill(site, "german", "Duits", "German")
    await add_pool(site, "Reserve")
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(PAGE)).text

    assert "Niet gebruikt door een flow" in page
    assert "<li>Duits</li>" in page
    assert "<li>Reserve</li>" in page


async def test_the_skills_page_links_to_the_overview(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    page = (await site.client.get(SKILLS)).text

    assert f'href="{PAGE}"' in page


async def test_only_those_who_may_read_the_organisation_see_the_page(site: Site) -> None:
    refused = {"group admin": GROUP_ADMIN, "other org": OUTSIDER, "agent": AGENT, "none": NO_ROLE}
    for name, principal in refused.items():
        await site.login_as(principal)
        assert (await site.client.get(PAGE)).status_code == 403, name
    await site.login_as(ORG_ADMIN)
    assert (await site.client.get(PAGE)).status_code == 200
