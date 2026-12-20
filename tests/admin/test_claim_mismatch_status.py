"""The claim block of System status: mismatch count and deprecation (ADR 0049 4a, ADR 0142)."""

from datetime import timedelta

from app.domain.authorization import Role
from app.domain.entitlements import LoginClaims
from tests.support.admin_site import Site

VIEWER = LoginClaims(
    "sub-root",
    "Root",
    roles=frozenset({Role.SUPERUSER}),
    entitlements=frozenset({"openplanner:superuser"}),
)
DISAGREES = LoginClaims(
    "sub-rich",
    "Rich",
    roles=frozenset({Role.AUDITOR}),
    organisations=frozenset({"demo"}),
    entitlements=frozenset({"openplanner:org_admin:demo"}),
)


async def _part(site: Site, lang: str = "nl") -> str:
    """Return the claims block of System status for the logged-in viewer."""
    await site.login_with(VIEWER)
    text = (await site.client.get(f"/admin/settings?lang={lang}")).text
    return text.split('id="claims-heading"')[1].split("<h3")[0]


async def test_shadow_without_a_difference_says_so_and_does_not_warn(shadow: Site) -> None:
    part = await _part(shadow)

    assert "<dd>0</dd>" in part
    assert "Geen afwijkingen" in part
    assert "chip--warning" not in part


async def test_shadow_counts_every_login_whose_claims_disagree_and_warns(shadow: Site) -> None:
    await shadow.login_with(DISAGREES)
    await shadow.login_with(DISAGREES)

    part = await _part(shadow)

    assert "<dd>2</dd>" in part
    assert "chip--warning" in part
    assert "auth.entitlement_mismatch" in part


async def test_a_mismatch_older_than_the_window_is_not_counted(shadow: Site) -> None:
    await shadow.login_with(DISAGREES)
    shadow.clock.advance(timedelta(days=31))

    part = await _part(shadow)

    assert "<dd>0</dd>" in part
    assert "30 dagen" in part


async def test_legacy_mode_does_not_measure_and_says_how_to_start(site: Site) -> None:
    part = await _part(site)

    assert "Niet gemeten" in part
    assert "shadow" in part
    assert "<dd>" not in part


async def test_the_english_page_names_the_count_in_english(shadow: Site) -> None:
    part = await _part(shadow, "en")

    assert "No differences" in part


async def test_in_entitlements_mode_there_is_nothing_to_compare(entitled: Site) -> None:
    await entitled.login_with(VIEWER)

    text = (await entitled.client.get("/admin/settings")).text

    assert 'id="claims-heading"' not in text


async def test_legacy_mode_is_marked_deprecated_with_the_way_out(site: Site) -> None:
    part = await _part(site)

    assert "chip--accent" in part
    assert "OIDC_CLAIM_MODE" in part
    assert "legacy" in part


async def test_shadow_mode_is_marked_deprecated_too(shadow: Site) -> None:
    part = await _part(shadow)

    assert "chip--accent" in part
    # Only the notice names the setting in shadow mode: the "not measured" text is legacy's.
    assert "OIDC_CLAIM_MODE" in part


async def test_the_deprecation_notice_is_in_english_on_the_english_page(site: Site) -> None:
    part = await _part(site, "en")

    assert "chip--accent" in part
    assert "deprecated" in part
    assert "vervalt" not in part
