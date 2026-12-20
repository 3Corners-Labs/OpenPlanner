"""The *Proxy* sub-tab of Advanced settings: report, networks, timeouts, WAF (ADR 0129 2a, 4)."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.config import Settings
from app.domain.proxy_settings import DOCUMENT_NAME, REPORT_NAME, document_serial
from tests.fakes.proxy_volume import report_text
from tests.support.admin_site import AUDITOR, SAME_ORIGIN, SUPER, Site, audit_rows
from tests.support.bundled_proxy import bundled, bundled_site

PAGE = "/admin/settings/proxy"
NETWORKS = f"{PAGE}/networks"


@pytest.fixture
def portal(tmp_path: Path) -> Path:
    return tmp_path / "portal-certs"


@pytest.fixture
def status(tmp_path: Path) -> Path:
    return tmp_path / "proxy-status"


@pytest.fixture
def settings(settings: Settings, tmp_path: Path) -> Settings:
    return bundled(settings, tmp_path)


@pytest.fixture
async def site(settings: Settings, admin_db: str) -> AsyncIterator[Site]:
    async with bundled_site(settings, admin_db) as running:
        yield running


def proxy_reports(status: Path, **fields: str | int) -> None:
    """Write the report as the proxy's entrypoint does."""
    (status / REPORT_NAME).write_text(report_text(**fields))  # type: ignore[arg-type]


async def test_without_a_report_the_page_says_so_and_offers_no_form(site: Site) -> None:
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert "Meegeleverde proxy" in text
    assert "De proxy heeft geen leesbaar rapport geschreven." in text
    assert f'action="{NETWORKS}"' not in text
    assert "Bron van het certificaat" in text  # the certificate source moved here


async def test_the_report_is_shown_with_a_checkbox_per_host_network(
    site: Site, status: Path
) -> None:
    proxy_reports(status)
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert "De proxy draait met de instellingen van de host" not in text
    assert f'action="{NETWORKS}"' in text
    assert 'name="trusted-0" value="10.20.30.0/28" checked' in text
    assert 'name="trusted-1" value="192.0.2.10" checked' in text
    assert "Time-outs die de proxy toepast" in text
    assert 'action="/admin/settings/topic/proxy"' in text  # the timeouts' own Save


async def test_unticking_a_network_writes_the_document_and_audits_the_change(
    site: Site, status: Path, portal: Path
) -> None:
    proxy_reports(status)
    await site.login_as(SUPER)

    saved = await site.client.post(
        NETWORKS, data={"trusted-0": "10.20.30.0/28"}, headers=SAME_ORIGIN
    )

    assert saved.status_code == 303
    assert saved.headers["location"].endswith("#proxy-networks-heading")
    # The page the browser follows to reloads the values, which writes the document.
    page = (await site.client.get(saved.headers["location"])).text
    document = (portal / DOCUMENT_NAME).read_text()
    assert "untrusted_networks=192.0.2.10" in document
    assert document_serial(document)
    # The proxy has not picked it up yet: its report names an older serial.
    assert "De proxy heeft de laatste wijziging nog niet opgepakt." in page
    rows = await audit_rows(site)
    assert any(row[5] and "proxy_untrusted_networks" in row[5] for row in rows)


async def test_an_entry_the_host_does_not_name_is_never_trusted(
    site: Site, status: Path, portal: Path
) -> None:
    proxy_reports(status)
    await site.login_as(SUPER)

    await site.client.post(
        NETWORKS,
        data={"trusted-0": "10.20.30.0/28", "trusted-1": "0.0.0.0/1"},
        headers=SAME_ORIGIN,
    )
    await site.client.get(PAGE)

    document = (portal / DOCUMENT_NAME).read_text()
    assert "0.0.0.0/1" not in document  # the portal can only drop, never add
    assert "untrusted_networks=192.0.2.10" in document


async def test_a_host_lock_refuses_the_change(site: Site, status: Path, portal: Path) -> None:
    proxy_reports(status, locked="networks")
    await site.login_as(SUPER)

    page = (await site.client.get(PAGE)).text
    refused = await site.client.post(NETWORKS, data={}, headers=SAME_ORIGIN)

    assert f'action="{NETWORKS}"' not in page
    assert "De host houdt dit in eigen hand" in page
    assert refused.status_code == 422
    assert (
        not (portal / DOCUMENT_NAME).exists()
        or "untrusted" not in (portal / DOCUMENT_NAME).read_text()
    )


async def test_without_a_report_a_change_is_refused(site: Site) -> None:
    await site.login_as(SUPER)

    refused = await site.client.post(NETWORKS, data={}, headers=SAME_ORIGIN)

    assert refused.status_code == 422
    assert "De proxy heeft geen rapport geschreven" in refused.text


async def test_a_refused_document_is_named_on_the_page(
    site: Site, status: Path, portal: Path
) -> None:
    serial = document_serial((portal / DOCUMENT_NAME).read_text())  # written at start
    proxy_reports(status, result="refused", reason="read_header_timeout", seen=serial)
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert "weigerde de instellingen van het portaal (regel read_header_timeout)" in text


async def test_the_auditor_reads_the_networks_without_a_form(site: Site, status: Path) -> None:
    proxy_reports(status, trusted_networks="10.20.30.0/28")
    await site.login_as(AUDITOR)

    text = (await site.client.get(PAGE)).text

    assert f'action="{NETWORKS}"' not in text
    assert "<code>192.0.2.10</code>" in text
    assert "niet vertrouwd" in text
    assert (await site.client.post(NETWORKS, data={}, headers=SAME_ORIGIN)).status_code == 403


async def test_a_shorter_timeout_is_written_to_the_document(
    site: Site, status: Path, portal: Path
) -> None:
    proxy_reports(status)
    await site.login_as(SUPER)

    saved = await site.client.post(
        "/admin/settings/topic/proxy",
        data={"proxy_read_header_timeout_seconds": "5"},
        headers=SAME_ORIGIN,
    )

    assert saved.status_code == 303
    assert saved.headers["location"].startswith(PAGE)
    await site.client.get(saved.headers["location"])
    assert "read_header_timeout=5" in (portal / DOCUMENT_NAME).read_text()


async def test_a_timeout_above_the_code_default_is_refused(site: Site, status: Path) -> None:
    proxy_reports(status)
    await site.login_as(SUPER)

    refused = await site.client.post(
        "/admin/settings/topic/proxy",
        data={"proxy_read_header_timeout_seconds": "11"},
        headers=SAME_ORIGIN,
    )

    assert refused.status_code == 422


async def test_ticking_every_network_trusts_the_hosts_whole_list_again(
    site: Site, status: Path, portal: Path
) -> None:
    proxy_reports(status)
    await site.login_as(SUPER)
    await site.client.post(NETWORKS, data={"trusted-0": "10.20.30.0/28"}, headers=SAME_ORIGIN)
    await site.client.get(PAGE)

    saved = await site.client.post(
        NETWORKS,
        data={"trusted-0": "10.20.30.0/28", "trusted-1": "192.0.2.10"},
        headers=SAME_ORIGIN,
    )
    await site.client.get(PAGE)

    assert saved.status_code == 303
    assert "untrusted_networks" not in (portal / DOCUMENT_NAME).read_text()


async def test_a_host_lock_on_the_timeouts_leaves_their_rows_without_a_form(
    site: Site, status: Path
) -> None:
    proxy_reports(status, locked="timeouts")
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert 'name="proxy_read_header_timeout_seconds"' not in text
    assert 'name="proxy_idle_timeout_seconds"' not in text
    assert 'name="proxy_log_lines_shown"' in text  # only the timeouts are the host's
    assert f'action="{NETWORKS}"' in text  # the networks stay the portal's


async def test_the_balancers_that_send_the_proxy_protocol_are_shown_read_only(
    site: Site, status: Path
) -> None:
    proxy_reports(status, protocol_networks="10.20.40.0/28")
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert "PROXY-protocol" in text
    assert "<li><code>10.20.40.0/28</code></li>" in text
    assert "proxy_protocol_networks" not in text  # no form: the host's alone


# ADR 0129 step 4: the WAF's mode, shown with the host's floor; the portal can only raise it.


async def test_the_waf_mode_and_the_hosts_floor_are_shown(site: Site, status: Path) -> None:
    proxy_reports(status, waf_mode="block", waf_floor="detect")
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert "Web application firewall (WAF)" in text
    assert "Modus nu: blokkeren. Ondergrens van de host: detecteren." in text
    assert 'name="proxy_waf_mode"' in text


async def test_a_proxy_without_a_waf_says_so(site: Site, status: Path) -> None:
    proxy_reports(status, waf_mode="")
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert "Deze proxy heeft nog geen WAF" in text


async def test_choosing_block_writes_the_document(site: Site, status: Path, portal: Path) -> None:
    proxy_reports(status)
    await site.login_as(SUPER)

    saved = await site.client.post(
        "/admin/settings/topic/proxy", data={"proxy_waf_mode": "block"}, headers=SAME_ORIGIN
    )
    await site.client.get(saved.headers["location"])

    assert saved.status_code == 303
    assert "waf_mode=block" in (portal / DOCUMENT_NAME).read_text()


async def test_the_portal_cannot_switch_the_waf_off(site: Site, status: Path) -> None:
    """Switching a protection off is never a portal setting (ADR 0042)."""
    proxy_reports(status)
    await site.login_as(SUPER)

    refused = await site.client.post(
        "/admin/settings/topic/proxy", data={"proxy_waf_mode": "off"}, headers=SAME_ORIGIN
    )

    assert refused.status_code == 422


async def test_a_host_lock_on_the_waf_leaves_its_mode_without_a_form(
    site: Site, status: Path
) -> None:
    proxy_reports(status, locked="waf")
    await site.login_as(SUPER)

    text = (await site.client.get(PAGE)).text

    assert 'name="proxy_waf_mode"' not in text
    assert 'name="proxy_read_header_timeout_seconds"' in text
    assert 'name="waf_burst_findings"' in text  # the alarm is the worker's, not the proxy's
