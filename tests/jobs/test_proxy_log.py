"""The worker passes the proxy's lines on, masked, at the proxy's level (ADR 0129 step 3)."""

import json
from datetime import UTC, datetime

from structlog.testing import capture_logs

from app.domain.client_pseudonym import ClientPseudonyms
from app.jobs.proxy_log import ProxyLogForwarder
from tests.fakes.clock import FixedClock


class Lines:
    """A ``ProxyLog`` that hands out the lines it is given once."""

    def __init__(self, *lines: str) -> None:
        self.lines = list(lines)

    def read_new(self) -> list[str]:
        lines, self.lines = self.lines, []
        return lines

    def tail(self, count: int) -> list[str]:
        return []


class Broken(Lines):
    def read_new(self) -> list[str]:
        raise ValueError("boom")


PSEUDONYMS = ClientPseudonyms(b"k" * 32)


def forwarder(source: Lines) -> ProxyLogForwarder:
    return ProxyLogForwarder(source, PSEUDONYMS, FixedClock(datetime(2026, 12, 20, tzinfo=UTC)))


def test_a_line_goes_to_the_system_log_and_a_refusal_to_the_security_log() -> None:
    source = Lines(
        json.dumps({"level": "info", "logger": "tls.obtain", "msg": "certificate obtained"}),
        json.dumps(
            {"level": "error", "logger": "tls.handshake", "msg": "handshake from 203.0.113.9:4"}
        ),
        "not a line",
    )

    with capture_logs() as logs:
        count = forwarder(source).run()

    assert count == 2
    first, second = logs
    assert (first["event"], first["log_level"], first["proxy_logger"]) == (
        "proxy.line",
        "info",
        "tls.obtain",
    )
    assert (second["event"], second["log_level"]) == ("proxy.security", "error")
    assert "203.0.113.9" not in second["text"]
    assert second["text"] == f"handshake from caller:{PSEUDONYMS.of('203.0.113.9')}"


def test_a_failure_is_logged_by_its_type_and_never_stops_the_worker() -> None:
    with capture_logs() as logs:
        count = forwarder(Broken()).run()

    assert count == 0
    assert logs == [
        {"event": "proxy.log.unreadable", "error": "ValueError", "log_level": "warning"}
    ]
