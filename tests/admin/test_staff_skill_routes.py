"""Skills of a person on the staff page (ADR 0121 step 2c, screen 5): grants, audit, scope."""

import re

import httpx

from app.domain.service_flows import FlowState
from tests.support.admin_site import (
    AUDITOR,
    GROUP_ADMIN,
    ORG_ADMIN,
    OUTSIDER,
    SAME_ORIGIN,
    SUPER,
    Site,
    audit_log,
    site_uow,
)
from tests.support.flow_seed import add_flow, publish_flow
from tests.support.flows import flow_ids
from tests.support.pool_flows import EVERYTHING, set_own_queue
from tests.support.skill_seed import add_pool, add_skill, archive_skill, limit, staff_id

SKILLS = "/admin/organisations/demo/skills"


async def grant(
    site: Site, member: int, org: str = "demo", skills: tuple[int, ...] = ()
) -> httpx.Response:
    """Post the skills form of ``member`` in ``org`` with ``skills`` ticked."""
    return await site.client.post(
        f"/admin/staff/{member}/skills/{org}",
        data={f"skill-{i}": "on" for i in skills},
        headers=SAME_ORIGIN,
    )


async def with_gina_and_a_skill(site: Site) -> tuple[int, int]:
    """Log everyone in, add the skill ``passport`` and return Gina's number and its id."""
    for principal in (GROUP_ADMIN, OUTSIDER, AUDITOR):
        await site.login_as(principal)
    gina = await staff_id(site, GROUP_ADMIN.subject)
    await site.login_as(ORG_ADMIN)
    return gina, await add_skill(site, "passport", "Paspoort", "Passport")


async def test_an_organisation_admin_grants_and_takes_away_a_skill_with_an_audit_trail(
    site: Site,
) -> None:
    gina, passport = await with_gina_and_a_skill(site)

    page = (await site.client.get(f"/admin/staff/{gina}")).text
    granted = await grant(site, gina, skills=(passport,))
    unchanged = await grant(site, gina, skills=(passport,))
    shown = (await site.client.get(granted.headers["location"])).text
    removed = await grant(site, gina)

    assert "Rechten bepalen wat Gina Group mag zien. Vaardigheden bepalen welke verzoeken" in page
    assert "Een wijziging geldt vanaf het volgende verzoek dat wordt opgepakt of gestart." in page
    assert f'action="/admin/staff/{gina}/skills/demo"' in page
    assert f'id="skill-{passport}" name="skill-{passport}" value="on">' in page  # not held yet
    assert granted.status_code == 303
    assert granted.headers["location"] == f"/admin/staff/{gina}?done=staff_skills_saved#skills"
    assert "De vaardigheden zijn opgeslagen." in shown
    assert f'id="skill-{passport}" name="skill-{passport}" value="on" checked' in shown
    assert unchanged.headers["location"] == f"/admin/staff/{gina}?done=unchanged#skills"
    assert "Er was niets gewijzigd." in (await site.client.get(unchanged.headers["location"])).text
    assert removed.headers["location"].endswith("done=staff_skills_saved#skills")
    events = [e for e in await audit_log(site) if e.action == "skills.manage"]
    assert [e.detail for e in events][1:] == [
        f"staff_skills.changed,staff:{gina},skill.add:passport",
        f"staff_skills.changed,staff:{gina},skill.remove:passport",
    ]
    assert all("Gina" not in repr(e) for e in events)


async def test_the_catalogue_counts_the_people_who_hold_a_skill(site: Site) -> None:
    gina, passport = await with_gina_and_a_skill(site)

    await grant(site, gina, skills=(passport,))
    row = (await site.client.get(SKILLS)).text.split("<td><code>passport</code></td>")[1]

    assert "<td>1</td>" in row.split("</tr>")[0]


async def test_a_viewer_without_the_right_sees_the_skills_as_a_list_and_cannot_change_them(
    site: Site,
) -> None:
    gina, passport = await with_gina_and_a_skill(site)
    await grant(site, gina, skills=(passport,))

    await site.login_as(AUDITOR)
    page = (await site.client.get(f"/admin/staff/{gina}")).text
    refused = await grant(site, gina)
    await site.login_as(GROUP_ADMIN)
    own = (await site.client.get(f"/admin/staff/{gina}")).text

    for text in (page, own):
        assert "<li>Paspoort</li>" in text
        assert f'action="/admin/staff/{gina}/skills/demo"' not in text
    assert refused.status_code == 403
    assert (await grant(site, gina)).status_code == 403


async def test_an_archived_skill_a_person_holds_stays_shown_and_can_be_taken_away(
    site: Site,
) -> None:
    gina, passport = await with_gina_and_a_skill(site)
    await grant(site, gina, skills=(passport,))
    await archive_skill(site, passport)

    page = (await site.client.get(f"/admin/staff/{gina}")).text
    kept = await grant(site, gina, skills=(passport,))
    removed = await grant(site, gina)
    again = await grant(site, gina, skills=(passport,))

    assert f'id="skill-{passport}" name="skill-{passport}" value="on" checked' in page
    assert "Gearchiveerd</span>" in page
    assert kept.headers["location"].endswith("done=unchanged#skills")
    assert removed.headers["location"].endswith("done=staff_skills_saved#skills")
    assert again.status_code == 422  # an archived skill is never newly granted
    assert 'href="#skills-demo"' in again.text
    assert "Een gekozen vaardigheid bestaat niet meer" in again.text


async def test_a_person_outside_the_scope_does_not_exist_for_the_grant(site: Site) -> None:
    await site.login_as(OUTSIDER)
    await site.login_as(ORG_ADMIN)
    otto = await staff_id(site, OUTSIDER.subject)
    await site.login_as(ORG_ADMIN)

    assert (await site.client.get(f"/admin/staff/{otto}")).status_code == 404
    assert (await grant(site, otto)).status_code == 404
    assert (await grant(site, otto, org="andere")).status_code == 403  # not their organisation


async def test_a_skill_needs_a_membership_in_the_organisation_it_belongs_to(site: Site) -> None:
    gina, passport = await with_gina_and_a_skill(site)
    otto = await staff_id(site, OUTSIDER.subject)
    await site.login_as(SUPER)

    page = (await site.client.get(f"/admin/staff/{otto}")).text
    response = await grant(site, otto, skills=(passport,))

    assert f'action="/admin/staff/{otto}/skills/andere"' in page
    assert f'action="/admin/staff/{otto}/skills/demo"' not in page  # not a member of demo
    assert response.status_code == 422
    assert "Deze persoon is geen lid van deze organisatie" in response.text
    assert 'href="#skills-demo"' in response.text
    assert gina  # Gina keeps her own membership and is not affected


async def test_a_skill_of_another_organisation_cannot_be_granted(site: Site) -> None:
    gina, _ = await with_gina_and_a_skill(site)
    await site.login_as(SUPER)
    theirs = await add_skill(site, "theirs", "Theirs", "Theirs", organisation="andere")

    response = await grant(site, gina, skills=(theirs,))

    assert response.status_code == 422
    assert "Een gekozen vaardigheid bestaat niet meer" in response.text
    assert not [e for e in await audit_log(site) if e.detail.startswith("staff_skills")]


async def test_the_staff_page_speaks_english(site: Site) -> None:
    gina, _ = await with_gina_and_a_skill(site)

    page = (await site.client.get(f"/admin/staff/{gina}", params={"lang": "en"})).text

    assert "Rights determine what Gina Group may see. Skills determine which requests" in page
    assert "Save skills" in page


async def test_cross_site_grants_are_refused(site: Site) -> None:
    gina, passport = await with_gina_and_a_skill(site)

    response = await site.client.post(
        f"/admin/staff/{gina}/skills/demo",
        data={f"skill-{passport}": "on"},
        headers={"sec-fetch-site": "cross-site"},
    )

    assert response.status_code == 403


async def test_more_ticks_than_the_organisation_can_have_skills_are_refused(site: Site) -> None:
    gina, passport = await with_gina_and_a_skill(site)
    limit(site, skills=2)

    response = await grant(site, gina, skills=tuple(range(passport, passport + 5)))

    assert response.status_code == 422
    assert 'href="#skills-demo"' in response.text
    assert "Een gekozen vaardigheid bestaat niet meer" in response.text
    assert 'href="/admin/staff" aria-current="page"' in response.text  # the entry stays active
    assert not [e for e in await audit_log(site) if e.detail.startswith("staff_skills")]


async def test_the_legend_names_the_organisation_beside_the_heading(
    site: Site,
) -> None:
    gina, _ = await with_gina_and_a_skill(site)

    page = (await site.client.get(f"/admin/staff/{gina}")).text

    assert '<h3 id="skills-demo-heading">' in page
    legend = re.search(r"<legend>(Toegekende vaardigheden bij [^<]+)</legend>", page)
    heading = re.search(r'<h3 id="skills-demo-heading">([^<]+)</h3>', page)
    assert legend is not None
    assert heading is not None
    assert legend.group(1).endswith(heading.group(1))


async def test_a_crafted_checkbox_name_is_ignored_and_never_a_server_error(site: Site) -> None:
    gina, passport = await with_gina_and_a_skill(site)
    crafted = {name: "on" for name in ("skill-\u00b2", "skill-\u0663", "skill--1", "skill-")}

    response = await site.client.post(
        f"/admin/staff/{gina}/skills/demo",
        data={f"skill-{passport}": "on", **crafted},
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 303


async def test_an_archived_skill_the_person_still_holds_is_saved_unchanged_at_the_limit(
    site: Site,
) -> None:
    gina, old = await with_gina_and_a_skill(site)
    fresh = await add_skill(site, "fresh", "Vers", "Fresh")
    await grant(site, gina, skills=(old, fresh))
    await archive_skill(site, old)
    limit(site, skills=1)  # one skill not archived (the limit) beside one archived and held

    saved = await grant(site, gina, skills=(old, fresh))

    assert saved.status_code == 303
    assert "done=unchanged" in saved.headers["location"]


async def _active_flow_needing(site: Site, passport: int) -> None:
    """Publish and activate the flow ``advies`` of ``demo``, which requires skill ``passport``."""
    await site.login_as(SUPER)  # publishing records who published
    await set_own_queue(site_uow(site))  # a flow on the own queue needs a service with one
    pool = await add_pool(site, "Loket", (passport,))
    await add_flow(site, "advies", pool, required_skill_ids=frozenset({passport}))
    await publish_flow(site)
    flow_id = (await flow_ids(site.app.state.engine))["advies"]
    async with site_uow(site).locked() as tx:
        await tx.set_flow_state(EVERYTHING, flow_id, FlowState.ACTIVE)


async def test_the_staff_page_says_which_active_flows_a_person_may_pick_up_and_why_not(
    site: Site,
) -> None:
    gina, passport = await with_gina_and_a_skill(site)
    await _active_flow_needing(site, passport)
    await site.login_as(ORG_ADMIN)

    without = (await site.client.get(f"/admin/staff/{gina}")).text
    await grant(site, gina, skills=(passport,))
    held = (await site.client.get(f"/admin/staff/{gina}")).text

    assert "Wat deze persoon mag oppakken" in without
    assert "Dit gaat alleen over vaardigheden." in without
    assert "Nee: mist Paspoort" in without
    assert "Balie 7" in without
    assert "Nee: mist" not in held
    assert "<td>Ja</td>" in held
    assert "<td>Paspoort</td>" in held


async def test_the_table_is_read_with_the_staff_view_right_and_lists_no_flow_that_is_only_a_draft(
    site: Site,
) -> None:
    gina, passport = await with_gina_and_a_skill(site)
    await site.login_as(SUPER)
    await add_flow(site, "concept", None)  # a draft: not in effect, so no row
    await site.login_as(AUDITOR)

    page = (await site.client.get(f"/admin/staff/{gina}")).text

    assert "Wat deze persoon mag oppakken" in page
    assert "Balie 7" not in page  # the draft is not in effect
    assert "<td>Geen vaardigheden</td>" in page  # the service's existing way of working is
