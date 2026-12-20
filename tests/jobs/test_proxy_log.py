"""The worker passes the proxy's lines on, masked, at the proxy's level (ADR 0129 steps 3, 4)."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from structlog.testing import capture_logs

from app.domain.audit import Category, Outcome
from app.domain.client_pseudonym import ClientPseudonyms
from app.domain.security_log import MANY_FINDINGS, WAF_BURST, SecurityLog
from app.domain.waf_burst import WafBurstWatch
from app.jobs.proxy_log import ProxyLogForwarder
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import BrokenUnitOfWork, InMemoryUnitOfWork, State
from tests.fakes.proxy_log import FakeProxyLog


class Broken(FakeProxyLog):
    def read_new(self) -> list[str]:
        raise ValueError("boom")


PSEUDONYMS = ClientPseudonyms(b"k" * 32)
NOW = datetime(2026, 12, 20, tzinfo=UTC)
VISITOR = "203.0.113.9"


def forwarder(
    source: FakeProxyLog, uow: InMemoryUnitOfWork | None = None, findings: int = 3
) -> ProxyLogForwarder:
    clock = FixedClock(NOW)
    security = SecurityLog(uow or InMemoryUnitOfWork(State()), clock, timedelta(minutes=15))
    burst = WafBurstWatch(findings, timedelta(minutes=5))
    return ProxyLogForwarder(source, PSEUDONYMS, clock, burst, security)


def finding(rule_id: int = 942100, ts: float = NOW.timestamp()) -> str:
    return json.dumps(
        {
            "level": "error",
            "ts": ts,
            "logger": "http.handlers.waf",
            "msg": "WAF finding",
            "rule_id": rule_id,
            "action": "warned",
            "severity": "critical",
            "attack": "sqli",
            "part": "arguments",
            "path_class": "booking-page",
            "client_ip": VISITOR,
        }
    )


async def test_a_line_goes_to_the_system_log_and_a_refusal_to_the_security_log() -> None:
    source = FakeProxyLog(
        json.dumps({"level": "info", "logger": "tls.obtain", "msg": "certificate obtained"}),
        json.dumps(
            {"level": "error", "logger": "tls.handshake", "msg": f"handshake from {VISITOR}:4"}
        ),
        "not a line",
    )

    with capture_logs() as logs:
        count = await forwarder(source).run()

    assert count == 2
    first, second = logs
    assert (first["event"], first["log_level"], first["proxy_logger"]) == (
        "proxy.line",
        "info",
        "tls.obtain",
    )
    assert (second["event"], second["log_level"]) == ("proxy.security", "error")
    assert VISITOR not in second["text"]
    assert second["text"] == f"handshake from caller:{PSEUDONYMS.of(VISITOR)}"


async def test_a_waf_finding_is_logged_with_its_fields_and_the_caller_pseudonym() -> None:
    with capture_logs() as logs:
        await forwarder(FakeProxyLog(finding())).run()

    (line,) = logs
    assert line == {
        "event": "proxy.waf.finding",
        "log_level": "error",
        "rule_id": 942100,
        "waf_action": "warned",
        "phase": None,
        "severity": "critical",
        "attack": "sqli",
        "score": None,
        "part": "arguments",
        "path_class": "booking-page",
        "client": PSEUDONYMS.of(VISITOR),
        "written_at": NOW.isoformat(),
    }


async def test_many_findings_of_one_caller_raise_one_security_event() -> None:
    uow = InMemoryUnitOfWork(State())
    lines = [finding(rule_id) for rule_id in (942100, 942200, 949110, 942300)]

    with capture_logs():
        await forwarder(FakeProxyLog(*lines), uow, findings=3).run()

    (event,) = uow.state.audit
    assert (event.action, event.outcome, event.reason) == (WAF_BURST, Outcome.DENIED, MANY_FINDINGS)
    assert event.category is Category.SECURITY
    assert event.detail == f"client:{PSEUDONYMS.of(VISITOR)}"
    assert VISITOR not in event.detail


async def test_a_burst_the_database_refuses_is_logged_and_the_lines_still_go() -> None:
    lines = [finding() for _ in range(3)]

    with capture_logs() as logs:
        count = await forwarder(FakeProxyLog(*lines), BrokenUnitOfWork(State()), findings=3).run()

    assert count == 3
    assert [line["event"] for line in logs].count("proxy.waf.finding") == 3
    assert {"event": "security_log.failed", "error": "OSError", "log_level": "warning"} in logs


async def test_a_failure_is_logged_by_its_type_and_never_stops_the_worker() -> None:
    with capture_logs() as logs:
        count = await forwarder(Broken()).run()

    assert count == 0
    assert logs == [
        {"event": "proxy.log.unreadable", "error": "ValueError", "log_level": "warning"}
    ]


async def test_on_the_volume_the_burst_reads_its_settings_live(tmp_path: Path) -> None:
    uow = InMemoryUnitOfWork(State())
    clock = FixedClock(NOW)
    threshold = [5]
    forwarding = ProxyLogForwarder.on_volume(
        tmp_path,
        b"k" * 32,
        clock,
        SecurityLog(uow, clock, timedelta(minutes=15)),
        burst_findings=lambda: threshold[0],
        burst_period=lambda: timedelta(minutes=5),
        max_callers=lambda: 1000,
    )
    threshold[0] = 2

    with capture_logs():
        await forwarding.run()  # the first read starts at the end of what is there
        (tmp_path / "proxy.log").write_text(finding() + "\n" + finding() + "\n")
        await forwarding.run()

    assert [event.action for event in uow.state.audit] == [WAF_BURST]
