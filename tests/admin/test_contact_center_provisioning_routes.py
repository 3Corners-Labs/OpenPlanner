"""The page *Inrichting* of an organisation's contact-center connection (ADR 0132 step 1)."""

from dataclasses import replace

from app.domain.contact_center_provisioning import Found, Inventory, ObjectKind, Wanted
from app.domain.ports import IntegrationError
from tests.fakes.integrations import FakeProvisioning
from tests.support.admin_site import ORG_ADMIN, SAME_ORIGIN, SUPER, Site
from tests.support.contact_center_site import PAGE, _connect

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
