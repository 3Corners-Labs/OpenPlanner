"""The proxy's settings document and its report, read and written (ADR 0129 steps 2, 4)."""

from datetime import UTC, datetime

import pytest

from app.domain.proxy_settings import (
    DOCUMENT_VERSION,
    NETWORKS_KEY,
    WAF_KEY,
    Result,
    WafMode,
    document_serial,
    read_report,
    render_document,
    untrusted_text,
    valid_networks,
)
from tests.fakes.proxy_volume import report_text


def lines(document: str) -> list[str]:
    """Return the document's ``key=value`` lines, comments left out."""
    return [line for line in document.splitlines() if line and not line.startswith("#")]


def test_a_document_without_choices_carries_only_its_version_and_serial() -> None:
    document = render_document({})

    assert lines(document)[0] == f"version={DOCUMENT_VERSION}"
    assert lines(document)[1].startswith("serial=")
    assert len(lines(document)) == 2


def test_the_document_carries_the_chosen_values_in_the_proxys_names() -> None:
    document = render_document(
        {
            NETWORKS_KEY: "192.0.2.10,  10.20.30.0/28",
            "proxy_read_header_timeout_seconds": 5,
            "proxy_idle_timeout_seconds": None,
        }
    )

    assert "untrusted_networks=192.0.2.10 10.20.30.0/28" in lines(document)
    assert "read_header_timeout=5" in lines(document)
    assert not any(line.startswith("idle_timeout=") for line in lines(document))


def test_a_list_that_is_no_list_of_networks_is_left_out_so_the_host_decides() -> None:
    document = render_document({NETWORKS_KEY: "192.0.2.10; rm -rf /"})

    assert not any(line.startswith("untrusted_networks") for line in lines(document))


def test_a_yes_or_no_is_never_written_as_a_number_of_seconds() -> None:
    document = render_document({"proxy_write_timeout_seconds": True})

    assert not any(line.startswith("write_timeout") for line in lines(document))


def test_the_serial_follows_the_values_and_nothing_else() -> None:
    first = document_serial(render_document({"proxy_write_timeout_seconds": 20}))
    again = document_serial(render_document({"proxy_write_timeout_seconds": 20}))
    other = document_serial(render_document({"proxy_write_timeout_seconds": 30}))

    assert first == again
    assert first != other
    assert len(first) == 64


def test_a_text_without_a_serial_has_none() -> None:
    assert document_serial("version=1\n") == ""


def test_a_full_report_is_read() -> None:
    report = read_report(report_text(seen="ab", applied="ab", locked="timeouts", read_header=5))

    assert report is not None
    assert report.written_at == datetime(2026, 1, 1, 8, tzinfo=UTC)
    assert report.result is Result.APPLIED
    assert report.host_networks == ("10.20.30.0/28", "192.0.2.10")
    assert report.timeouts[0].name == "read_header_timeout"
    assert (report.timeouts[0].seconds, report.timeouts[0].host_max) == (5, 10)
    assert report.locks("proxy_write_timeout_seconds")
    assert not report.locks(NETWORKS_KEY)
    assert not report.pending("ab")
    assert report.pending("cd")


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        report_text().replace("version=1", "version=2"),
        report_text().replace("result=applied", "result=maybe"),
        report_text().replace("written_at=2026-01-01T08:00:00Z", "written_at=yesterday"),
        report_text().replace("read_header_timeout=10\n", "read_header_timeout=ten\n"),
        report_text().replace("idle_timeout_max=120\n", ""),
    ],
)
def test_a_report_that_cannot_be_read_is_none_never_an_empty_one(text: str | None) -> None:
    assert read_report(text) is None


@pytest.mark.parametrize(
    ("text", "valid"),
    [
        ("", True),
        ("192.0.2.10, 10.20.30.0/28", True),
        ("2001:db8::/48\n192.0.2.10", True),
        ("example.nl", False),
        (", ".join(f"10.0.{n}.0/24" for n in range(33)), False),
    ],
)
def test_the_networks_setting_takes_addresses_and_ranges_only(text: str, valid: bool) -> None:
    assert valid_networks(text) is valid


def test_keeping_some_networks_names_the_others_as_the_host_wrote_them() -> None:
    host = ("10.20.30.0/28", "192.0.2.10")

    assert untrusted_text(host, {"10.20.30.0/28"}) == "192.0.2.10"
    assert untrusted_text(host, set(host)) == ""
    assert untrusted_text(host, set()) == "10.20.30.0/28, 192.0.2.10"


def test_a_network_the_host_does_not_trust_cannot_be_kept_into_trust() -> None:
    assert untrusted_text(("192.0.2.10",), {"192.0.2.10", "0.0.0.0/0"}) == ""


def test_the_balancers_that_send_the_proxy_protocol_are_read_and_may_be_absent() -> None:
    """ADR 0129 step 2b; a report of a 2a proxy has no such line, and reads as none."""
    named = read_report(report_text(protocol_networks="10.20.40.0/28 192.0.2.20"))
    older = read_report(report_text().replace("proxy_protocol_networks=\n", ""))

    assert named is not None
    assert named.protocol_networks == ("10.20.40.0/28", "192.0.2.20")
    assert older is not None
    assert older.protocol_networks == ()


@pytest.mark.parametrize(
    ("chosen", "line"), [("detect", "waf_mode=detect"), ("block", "waf_mode=block")]
)
def test_the_portals_waf_mode_is_written(chosen: str, line: str) -> None:
    assert line in lines(render_document({WAF_KEY: chosen}))


@pytest.mark.parametrize("chosen", ["off", "BLOCK", "block\nwaf_mode=off", None, True])
def test_a_waf_mode_the_portal_cannot_choose_is_left_out(chosen: object) -> None:
    """The portal can only raise the mode (ADR 0042), so off is never sent."""
    assert not any(
        line.startswith("waf_mode") for line in lines(render_document({WAF_KEY: chosen}))
    )


def test_the_waf_mode_and_the_hosts_floor_are_read() -> None:
    report = read_report(report_text(waf_mode="block", waf_floor="off", locked="waf"))

    assert report is not None
    assert (report.waf_mode, report.waf_floor) == (WafMode.BLOCK, WafMode.OFF)
    assert report.locks(WAF_KEY)


def test_a_report_of_an_image_without_a_waf_has_no_mode() -> None:
    report = read_report(report_text(waf_mode=""))

    assert report is not None
    assert (report.waf_mode, report.waf_floor) == (None, None)


@pytest.mark.parametrize(("mode", "floor"), [("strict", "detect"), ("block", ""), ("block", "x")])
def test_a_report_with_an_unknown_waf_mode_cannot_be_read(mode: str, floor: str) -> None:
    assert read_report(report_text(waf_mode=mode, waf_floor=floor)) is None
