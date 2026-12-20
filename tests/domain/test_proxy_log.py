"""The proxy's own lines, read and masked before they reach any log (ADR 0129 steps 3, 4)."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.client_pseudonym import ClientPseudonyms
from app.domain.proxy_log import (
    FINDING_MESSAGE,
    LINE_MAX,
    MESSAGE_MAX,
    WAF_LOGGER,
    PathClass,
    ProxyLineKind,
    WafAction,
    WafFinding,
    WafPart,
    WafSeverity,
    mask,
    parse_line,
    parse_lines,
)

PSEUDONYMS = ClientPseudonyms(b"k" * 32)
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)


def caller(address: str) -> str:
    return f"caller:{PSEUDONYMS.of(address)}"


@pytest.mark.parametrize(
    ("text", "masked"),
    [
        (
            "http: TLS handshake error from 203.0.113.9:51234: EOF",
            f"http: TLS handshake error from {caller('203.0.113.9')}: EOF",
        ),
        ("from [2001:db8::7]:443 refused", f"from {caller('2001:db8::7')} refused"),
        ("error:2001:db8::7 refused", f"error:{caller('2001:db8::7')} refused"),
        ("::ffff:203.0.113.9 came", f"{caller('203.0.113.9')} came"),  # one caller, two spellings
        ("GET /m/0123456789abcdef failed", "GET <path> failed"),  # no token in a path survives
        ("uri=/m/x and path:/m/y", "uri=<path> and path:<path>"),
        ("for booking.test/m/x refused", "for booking.test<path> refused"),  # inside a word
        (
            "map[uri:/m/x] and [::1]/m/y and ../m/z",
            f"map[uri:<path> and {caller('::1')}<path> and ..<path>",
        ),
        ("asked %2Fm%2Fx here", "asked <path> here"),  # an encoded path too
        (
            "from 203.0.113.9:8443/m/x",
            f"from {caller('203.0.113.9')}<path>",
        ),  # the address before the path
        ("connection from 203.0.113.9.", f"connection from {caller('203.0.113.9')}."),
        ("version 1.2.3.4.5 is no address", "version 1.2.3.4.5 is no address"),
        ("key aBcDeF0123456789ghij0 seen", "key <token> seen"),
        ("see https://acme.example/dir?token=x now", "see <url> now"),
        ("line\nbreak\x07bell", "line break bell"),
        ("at 12:30:45 on 2.11.7", "at 12:30:45 on 2.11.7"),  # a time and a version: no address
        ("ratio 1/2", "ratio 1<path>"),  # strict: every slash starts a path
    ],
)
def test_a_message_keeps_no_address_path_or_url_in_clear(text: str, masked: str) -> None:
    assert mask(text, PSEUDONYMS) == masked


def test_a_long_message_is_cut() -> None:
    masked = mask("word " * MESSAGE_MAX, PSEUDONYMS)

    assert len(masked) == MESSAGE_MAX
    assert masked.endswith("…")


def test_of_a_caddy_line_only_time_level_logger_and_the_masked_message_are_kept() -> None:
    text = json.dumps(
        {
            "level": "error",
            "ts": 1766221200.5,
            "logger": "http.handlers.reverse_proxy",
            "msg": "aborting with incomplete response",
            "error": "write tcp 172.31.240.2:8443->203.0.113.9:51234: broken pipe",
            "request": {"remote_ip": "203.0.113.9", "uri": "/m/0123456789abcdef"},
        }
    )

    line = parse_line(text, PSEUDONYMS, NOW)

    assert line is not None
    assert line.at == datetime.fromtimestamp(1766221200.5, UTC)
    assert line.level == "error"
    assert line.logger == "http.handlers.reverse_proxy"
    assert "203.0.113.9" not in line.message
    assert "0123456789abcdef" not in line.message  # the request field is never read
    assert line.message.startswith("aborting with incomplete response: write tcp caller:")
    assert line.kind is ProxyLineKind.SYSTEM


@pytest.mark.parametrize(
    ("logger", "kind"),
    [
        ("tls.handshake", ProxyLineKind.SECURITY),
        ("proxy.refused", ProxyLineKind.SECURITY),
        ("http.handlers.waf", ProxyLineKind.SECURITY),
        ("http.stdlib", ProxyLineKind.SECURITY),  # Go's "TLS handshake error from ..."
        ("tls.obtain", ProxyLineKind.SYSTEM),
        ("entrypoint", ProxyLineKind.SYSTEM),
    ],
)
def test_security_lines_are_told_apart_by_their_logger(logger: str, kind: ProxyLineKind) -> None:
    line = parse_line(json.dumps({"logger": logger, "msg": "x"}), PSEUDONYMS, NOW)

    assert line is not None
    assert line.kind is kind


@pytest.mark.parametrize(
    ("level", "mapped"),
    [
        ("warn", "warning"),
        ("WARN", "warning"),
        ("panic", "critical"),
        ("fatal", "critical"),
        ("debug", "debug"),
        ("chatty", "info"),
        (None, "info"),
    ],
)
def test_the_proxys_levels_map_onto_ours(level: str | None, mapped: str) -> None:
    line = parse_line(json.dumps({"level": level, "msg": "x"}), PSEUDONYMS, NOW)

    assert line is not None
    assert line.level == mapped


@pytest.mark.parametrize("logger", ["Bad Logger", "a" * 65, "tls/obtain", 7, None])
def test_a_logger_outside_the_alphabet_is_written_as_caddy(logger: object) -> None:
    line = parse_line(json.dumps({"logger": logger, "msg": "x"}), PSEUDONYMS, NOW)

    assert line is not None
    assert line.logger == "caddy"


@pytest.mark.parametrize("ts", ["yesterday", True, 1e30, None])
def test_a_line_without_a_usable_time_gets_the_time_of_reading(ts: object) -> None:
    line = parse_line(json.dumps({"ts": ts, "msg": "x"}), PSEUDONYMS, NOW)

    assert line is not None
    assert line.at == NOW


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[1, 2]",
        json.dumps({"level": "info"}),
        json.dumps({"msg": "   "}),
        json.dumps({"msg": 7}),
        json.dumps({"msg": "x" * LINE_MAX}),
    ],
)
def test_what_is_no_line_of_the_proxy_is_skipped(text: str) -> None:
    assert parse_line(text, PSEUDONYMS, NOW) is None


def test_lines_keep_their_order_and_skip_the_others() -> None:
    texts = [json.dumps({"msg": "first"}), "garbage", json.dumps({"msg": "second"})]

    assert [line.message for line in parse_lines(texts, PSEUDONYMS, NOW)] == ["first", "second"]


def _finding(**fields: object) -> str:
    line: dict[str, object] = {
        "level": "error",
        "ts": NOW.timestamp(),
        "logger": "http.handlers.waf",
        "msg": "WAF finding",
        "rule_id": 949110,
        "action": "blocked",
        "phase": 2,
        "severity": "critical",
        "attack": "anomaly-evaluation",
        "score": 15,
        "path_class": "booking-management",
        "client_ip": "203.0.113.9",
    }
    line.update(fields)
    return json.dumps({k: v for k, v in line.items() if v is not None})


def test_a_waf_finding_keeps_its_checked_fields_and_the_caller_pseudonym() -> None:
    line = parse_line(_finding(part="arguments"), PSEUDONYMS, NOW)

    assert line is not None
    assert line.finding == WafFinding(
        949110,
        "blocked",
        2,
        "critical",
        "anomaly-evaluation",
        15,
        "arguments",
        "booking-management",
        PSEUDONYMS.of("203.0.113.9"),
    )
    assert line.kind is ProxyLineKind.SECURITY
    assert line.message == (
        "WAF blocked a request to booking-management: rule 949110 (anomaly-evaluation, "
        f"critical) in arguments, phase 2, score 15, caller:{PSEUDONYMS.of('203.0.113.9')}"
    )


def test_a_finding_with_an_error_text_beside_it_is_still_a_finding() -> None:
    line = parse_line(_finding(error="Zx9TokenThatMustNeverReachALog0123"), PSEUDONYMS, NOW)

    assert line is not None
    assert line.finding is not None
    assert "Zx9Token" not in line.message


def test_a_finding_of_a_child_of_the_waf_logger_is_a_finding() -> None:
    line = parse_line(_finding(logger="http.handlers.waf.rules"), PSEUDONYMS, NOW)

    assert line is not None
    assert line.finding is not None
    assert line.finding.rule_id == 949110


@pytest.mark.parametrize(
    ("field", "value", "kept"),
    [
        ("phase", 9, None),
        ("severity", "jan@voorbeeld.nl", None),
        ("attack", "sqli in /b/m/Zx9TokenThatMustNeverReachALog0123", None),
        ("score", float("nan"), None),
        ("score", -1, None),
        ("part", "ARGS:email", None),
        ("path_class", "/b/m/Zx9TokenThatMustNeverReachALog0123", "other"),
        ("client_ip", "jan@voorbeeld.nl", "unknown"),
    ],
)
def test_a_waf_field_that_breaks_its_form_is_left_out(
    field: str, value: object, kept: object
) -> None:
    line = parse_line(_finding(**{field: value}), PSEUDONYMS, NOW)

    assert line is not None
    assert line.finding is not None
    names = {"client_ip": "caller"}
    assert getattr(line.finding, names.get(field, field)) == kept
    assert "voorbeeld" not in line.message
    assert "Zx9Token" not in line.message


@pytest.mark.parametrize(
    "fields",
    [
        {"rule_id": None},
        {"rule_id": 0},
        {"rule_id": True},
        {"rule_id": "942100"},
        {"rule_id": 1.5},
        {"action": None},
        {"action": "deleted everything"},
    ],
)
def test_a_waf_finding_without_a_rule_or_an_action_is_masked_like_any_line(
    fields: dict[str, object],
) -> None:
    line = parse_line(_finding(**fields), PSEUDONYMS, NOW)

    assert line is not None
    assert line.finding is None
    assert line.message == "WAF finding"


def test_another_line_of_the_waf_is_masked() -> None:
    text = json.dumps(
        {"level": "warn", "logger": "http.handlers.waf", "msg": "Failed to close /b/m/abc"}
    )

    line = parse_line(text, PSEUDONYMS, NOW)

    assert line is not None
    assert (line.finding, line.message) == (None, "Failed to close <path>")


WAFLOG = Path(__file__).parents[2] / "deploy/proxy/waflog/waflog.go"


def _go_map(name: str) -> dict[str, str]:
    """Return the entries of the Go map ``name`` in the proxy's log encoder."""
    source = WAFLOG.read_text()
    body = source.split(f"var {name} = map[string]", 1)[1].split("\n}\n", 1)[0]
    return dict(re.findall(r'"([^"]+)":\s*"?([^",\s]+)"?', body))


def _go_const(name: str) -> str:
    found = re.search(rf'const {name} = "([^"]+)"', WAFLOG.read_text())
    assert found is not None
    return found.group(1)


def test_the_encoder_and_this_parser_name_the_same_values() -> None:
    """A class the encoder adds, and this module does not know, would be read as nothing."""
    assert _go_const("LoggerName") == WAF_LOGGER
    assert _go_const("FindingMessage") == FINDING_MESSAGE
    assert {*_go_map("pathClasses").values(), "other"} == set(PathClass)
    assert set(_go_map("parts").values()) == set(WafPart)
    assert set(_go_map("severities")) == set(WafSeverity)
    assert {*_go_map("actions").values(), "warned"} == set(WafAction)
