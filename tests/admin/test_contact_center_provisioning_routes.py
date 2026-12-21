"""The page *Inrichting* of an organisation's contact-center connection (ADR 0132 steps 1-4)."""

import base64
import json
from dataclasses import replace

from app.domain.contact_center_provisioning import (
    Found,
    Inventory,
    ObjectKind,
    ProvisionedObject,
    Wanted,
)
from app.domain.ports import IntegrationError
from tests.fakes.integrations import FakeProvisioning
from tests.support.admin_site import ORG_ADMIN, SAME_ORIGIN, SUPER, Site, site_uow
from tests.support.contact_center_site import PAGE, _connect
from tests.support.domain import NOW

PROVISIONING = f"{PAGE}/contact-center/provisioning"
TEAM = Wanted(ObjectKind.TEAM, "DEMO_balie", "demo_balie", "", ("balie",))
CHANNEL = Wanted(ObjectKind.CHANNEL, "Eigen kanaal", "eigen kanaal", "WORK_ITEM", ("balie",))
HELD = Inventory((Found(ObjectKind.TEAM, "DEMO_balie", "demo_balie"),))


def _provisioning(site: Site, adapter: FakeProvisioning) -> FakeProvisioning:
    """Put a fake in place of the platform: no test reads a real contact center."""
    state = site.app.state
    state.integrations = replace(state.integrations, provisioning=adapter)
    return adapter


async def _compare(site: Site, **params: str) -> str:
    """Press *Compare with the contact center* and return the page it answers."""
    response = await site.client.post(PROVISIONING, params=params, headers=SAME_ORIGIN)
    assert response.status_code == 200
    return response.text


async def test_opening_the_page_asks_the_tenant_nothing(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(HELD, (TEAM, CHANNEL)))

    page = (await site.client.get(PROVISIONING)).text

    assert adapter.read == []
    assert "Teams" in page
    assert "nog niet gevraagd" in page
    assert f'<form method="post" action="{PROVISIONING}">' in page
    assert "Ontbreekt" not in page
    assert "aanwezig," not in page


async def test_the_comparison_shows_what_is_there_and_what_is_missing(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(HELD, (TEAM, CHANNEL)))

    page = await _compare(site)

    assert adapter.read == [1]
    assert "nog niet gevraagd" not in page
    assert "<code>DEMO</code>" in page
    assert "Teams" in page
    assert "Kanalen" in page
    assert "Aanwezig" in page
    assert "Ontbreekt" in page
    assert "Naam uit de groep, zonder prefix" in page
    assert "1 aanwezig, 1 ontbreekt, 0 in de weg, 0 onbekend" in page
    assert 'href="/admin/organisations/demo/integrations"' in page


async def test_the_card_links_to_the_page_once_connected(site: Site) -> None:
    await site.login_as(SUPER)
    assert PROVISIONING not in (await site.client.get(PAGE)).text

    await _connect(site)

    assert f'href="{PROVISIONING}"' in (await site.client.get(PAGE)).text


async def test_without_a_connection_the_page_says_so_and_reads_nothing(site: Site) -> None:
    await site.login_as(SUPER)
    adapter = _provisioning(site, FakeProvisioning())

    page = await site.client.get(PROVISIONING)
    compared = await _compare(site)

    assert page.status_code == 200
    assert "geen eigen contactcenterkoppeling" in page.text
    assert "geen eigen contactcenterkoppeling" in compared
    assert adapter.read == []
    assert "<table" not in page.text
    assert "<form" not in page.text.split("<main", 1)[-1]


async def test_a_refused_tenant_is_said_with_its_code_and_nothing_is_called_missing(
    site: Site,
) -> None:
    await _connect(site)
    adapter = FakeProvisioning(extra=(TEAM,))
    adapter.failure = IntegrationError("rejected_403", retryable=False)
    _provisioning(site, adapter)

    page = await _compare(site)

    assert "kon niet gelezen worden (rejected_403)" in page
    assert "Onbekend" in page
    assert "Ontbreekt" not in page


async def test_the_organisation_admin_is_refused(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning())
    await site.login_as(ORG_ADMIN)

    assert (await site.client.get(PROVISIONING)).status_code == 403
    refused = await site.client.post(PROVISIONING, headers=SAME_ORIGIN)
    assert refused.status_code == 403
    assert adapter.read == []


OWN = Wanted(ObjectKind.FLOW, "Eigen flow", "eigen flow", "", ("balie",), foreign=True)
OURS = Wanted(
    ObjectKind.FLOW,
    "DEMO_openplanner_flow",
    "demo_openplanner_flow",
    "OpenPlanner flow 1 b",
    ("balie",),
    family="OpenPlanner flow ",
)
OLD = Found(
    ObjectKind.FLOW, "DEMO_openplanner_flow", "demo_openplanner_flow", "OpenPlanner flow 1 a", "f-1"
)


async def test_flows_show_the_groups_own_and_an_out_of_date_one_of_ours(site: Site) -> None:
    await _connect(site)
    _provisioning(site, FakeProvisioning(Inventory((*HELD.found, OLD)), (TEAM, OWN, OURS)))

    page = await _compare(site)
    english = await _compare(site, lang="en")

    assert "Flows" in page
    assert "Eigen flow van de groep" in page
    assert "Verouderd" in page
    assert "met de hand in Control Hub" in page
    assert "1 aanwezig, 1 ontbreekt, 0 in de weg, 0 onbekend, 1 verouderd" in page
    assert "own flow: OpenPlanner checks it" in english
    assert "Out of date" in english


async def test_the_page_answers_in_english(site: Site) -> None:
    await _connect(site)
    _provisioning(site, FakeProvisioning(HELD, (TEAM,)))

    page = await _compare(site, lang="en")

    assert "Setup" in page
    assert "Present" in page


async def test_a_comparison_from_another_site_is_refused_and_asks_nothing(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(HELD, (TEAM,)))

    refused = await site.client.post(PROVISIONING, headers={"sec-fetch-site": "same-site"})

    assert refused.status_code == 403
    assert adapter.read == []


# Apply and the prefix (ADR 0132 step 2) ----------------------------------------------------------

APPLY = f"{PROVISIONING}/apply"
PREFIX = f"{PAGE}/contact-center/prefix"
SKILL = Wanted(ObjectKind.SKILL, "DEMO_intake", "demo_intake")


def _writes(site: Site, *, on: bool = True) -> None:
    """Set the installation's write switch (class B) for the rest of the test."""
    state = site.app.state
    state.settings = state.settings.model_copy(update={"contact_center_provisioning_write": on})


def _digest(page: str) -> str:
    """Return the plan digest the page's Apply form carries."""
    start = page.index('name="plan" value="') + len('name="plan" value="')
    return page[start : page.index('"', start)]


async def test_with_the_switch_off_the_page_offers_no_apply_and_says_why(site: Site) -> None:
    await _connect(site)
    _provisioning(site, FakeProvisioning(HELD, (TEAM, SKILL)))

    page = await _compare(site)

    assert "CONTACT_CENTER_PROVISIONING_WRITE" in page
    assert f'action="{APPLY}"' not in page


async def test_apply_makes_what_the_shown_plan_missed_and_shows_the_result(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(HELD, (TEAM, SKILL)))
    _writes(site)

    page = await _compare(site)
    assert f'action="{APPLY}"' in page
    assert "de 1 ontbrekende objecten met de prefix DEMO" in page
    done = await site.client.post(APPLY, data={"plan": _digest(page)}, headers=SAME_ORIGIN)

    assert done.status_code == 200
    assert "Resultaat van Toepassen" in done.text
    assert "Gemaakt" in done.text
    assert [name for _, name, _ in adapter.created] == ["DEMO_intake"]
    card = (await site.client.get(PAGE)).text
    assert "Vastgezet" in card
    assert f'action="{PREFIX}"' not in card


async def test_apply_on_a_plan_that_changed_makes_nothing(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(HELD, (TEAM, SKILL)))
    _writes(site)

    done = await site.client.post(APPLY, data={"plan": "0" * 64}, headers=SAME_ORIGIN)

    assert done.status_code == 200
    assert "veranderd sinds de vergelijking" in done.text
    assert adapter.created == []


async def test_a_refusal_shows_the_platforms_code_and_reason(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(HELD, (TEAM, SKILL)))
    adapter.refuse = {"DEMO_intake"}
    _writes(site)

    page = await _compare(site)
    done = await site.client.post(APPLY, data={"plan": _digest(page)}, headers=SAME_ORIGIN)

    assert "Geweigerd" in done.text
    assert "<code>rejected_400</code>" in done.text
    assert "name taken" in done.text
    assert 'role="alert"' in done.text


async def test_the_prefix_is_chosen_on_the_card_and_refused_when_malformed(site: Site) -> None:
    await _connect(site)
    _provisioning(site, FakeProvisioning())

    card = (await site.client.get(PAGE)).text
    assert f'action="{PREFIX}"' in card
    assert 'value="DEMO"' in card
    saved = await site.client.post(PREFIX, data={"prefix": "ACME_1"}, headers=SAME_ORIGIN)
    refused = await site.client.post(PREFIX, data={"prefix": "acme"}, headers=SAME_ORIGIN)

    assert saved.status_code == 303
    assert "done=provisioning_prefix_saved" in saved.headers["location"]
    assert "done=provisioning_prefix_invalid" in refused.headers["location"]
    assert 'value="ACME_1"' in (await site.client.get(PAGE)).text


async def test_apply_and_the_prefix_are_the_superusers_and_same_origin_only(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(HELD, (TEAM, SKILL)))
    _writes(site)

    cross = {"sec-fetch-site": "same-site"}
    assert (await site.client.post(APPLY, data={"plan": ""}, headers=cross)).status_code == 403
    assert (await site.client.post(PREFIX, data={"prefix": "X1"}, headers=cross)).status_code == 403
    await site.login_as(ORG_ADMIN)
    for url in (APPLY, PREFIX):
        assert (await site.client.post(url, headers=SAME_ORIGIN)).status_code == 403
    assert adapter.created == []
    assert adapter.read == []


async def test_apply_answers_in_english(site: Site) -> None:
    await _connect(site)
    _provisioning(site, FakeProvisioning(HELD, (TEAM, SKILL)))
    _writes(site)

    page = await _compare(site, lang="en")

    assert "Apply makes the 1 missing objects with the prefix DEMO" in page


# Remove (ADR 0132 step 4) -------------------------------------------------------------------------

REMOVE = f"{PROVISIONING}/remove"
MADE = (
    ProvisionedObject(ObjectKind.TEAM, "DEMO_balie", "t-1", NOW),
    ProvisionedObject(ObjectKind.FLOW, "DEMO_openplanner_flow", "f-1", NOW),
)
MADE_HELD = Inventory(
    tuple(Found(i.kind, i.name, i.name.casefold(), ident=i.platform_id) for i in MADE)
)


async def _recorded(site: Site) -> None:
    """Record what an earlier *Apply* made, with the prefix it fixed."""
    async with site_uow(site).locked() as tx:
        organisation = await tx.get_organisation("demo")
        assert organisation is not None
        assert organisation.id is not None
        await tx.save_provisioning_prefix(organisation.id, "DEMO", NOW)
        for item in MADE:
            await tx.add_provisioned_object(organisation.id, item)


async def test_remove_needs_the_prefix_typed_and_offers_the_flow_as_download(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(MADE_HELD, (TEAM,)))
    _writes(site)
    await _recorded(site)

    page = (await site.client.get(PROVISIONING)).text
    assert f'action="{REMOVE}"' in page
    assert "de 2 objecten weg die OpenPlanner met de prefix DEMO" in page
    wrong = await site.client.post(REMOVE, data={"prefix": "ACME"}, headers=SAME_ORIGIN)
    assert "de getypte prefix is niet die van deze organisatie" in wrong.text
    assert adapter.deleted == []
    done = await site.client.post(REMOVE, data={"prefix": "DEMO"}, headers=SAME_ORIGIN)

    assert done.status_code == 200
    assert "Resultaat van Verwijderen" in done.text
    assert "Verwijderd" in done.text
    assert adapter.deleted == [(ObjectKind.FLOW, "f-1"), (ObjectKind.TEAM, "t-1")]
    assert 'download="DEMO_openplanner_flow.json"' in done.text
    encoded = done.text.split("data:application/json;base64,", 1)[1].split('"', 1)[0]
    assert json.loads(base64.b64decode(encoded)) == {"name": "DEMO_openplanner_flow"}
    assert f'action="{REMOVE}"' not in done.text
    card = (await site.client.get(PAGE)).text
    assert f'action="{PREFIX}"' in card


async def test_with_the_switch_off_the_page_offers_no_remove_and_says_why(site: Site) -> None:
    await _connect(site)
    _provisioning(site, FakeProvisioning(MADE_HELD))
    await _recorded(site)

    page = (await site.client.get(PROVISIONING)).text

    assert "verwijdert niets uit een contactcenter" in page
    assert f'action="{REMOVE}"' not in page


async def test_remove_is_the_superusers_and_same_origin_only(site: Site) -> None:
    await _connect(site)
    adapter = _provisioning(site, FakeProvisioning(MADE_HELD))
    _writes(site)
    await _recorded(site)

    cross = {"sec-fetch-site": "same-site"}
    refused = await site.client.post(REMOVE, data={"prefix": "DEMO"}, headers=cross)
    await site.login_as(ORG_ADMIN)
    denied = await site.client.post(REMOVE, data={"prefix": "DEMO"}, headers=SAME_ORIGIN)

    assert (refused.status_code, denied.status_code) == (403, 403)
    assert adapter.deleted == []


async def test_remove_answers_in_english(site: Site) -> None:
    await _connect(site)
    _provisioning(site, FakeProvisioning(MADE_HELD))
    _writes(site)
    await _recorded(site)

    page = (await site.client.get(PROVISIONING, params={"lang": "en"})).text
    done = await site.client.post(
        REMOVE, params={"lang": "en"}, data={"prefix": "DEMO"}, headers=SAME_ORIGIN
    )

    assert "Remove deletes the 2 objects OpenPlanner made with the prefix DEMO" in page
    assert "Outcome of Remove" in done.text
    assert "Download DEMO_openplanner_flow (JSON)" in done.text
