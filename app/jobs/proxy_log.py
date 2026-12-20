"""Passes the bundled proxy's own log lines on, masked, from the worker (ADR 0129 steps 3 and 4).

Each round of the worker reads the lines the proxy wrote since the last round
(``ProxyLog.read_new``), keeps of each its time, level, logger and masked message
(``app.domain.proxy_log``), and logs it as ``proxy.line`` (system) or ``proxy.security``
(security) at the proxy's own level. A finding of the WAF is logged as ``proxy.waf.finding``
with its fields (rule, action, classes, caller pseudonym), and counted per caller: one that has
``waf_burst_findings`` within ``waf_burst_minutes`` raises the security event ``waf.burst``
(``app.domain.waf_burst``). From there each line takes the way of every other line: the masking
processor, stdout and the log destinations of ADR 0085. A failure is logged by the exception's
type and never stops the loop.
"""

import logging
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import structlog

from app.adapters.proxy_log import FileProxyLog
from app.domain.audit import Outcome
from app.domain.client_pseudonym import ClientPseudonyms
from app.domain.ports import Clock, ProxyLog
from app.domain.proxy_log import ProxyLine, ProxyLineKind, parse_lines
from app.domain.security_log import MANY_FINDINGS, WAF_BURST, SecurityLog
from app.domain.waf_burst import WafBurstWatch

log = structlog.get_logger()


class ProxyLogForwarder:
    """Forwards the proxy's new lines to this process's log.

    Args:
        source: The proxy's log file.
        pseudonyms: Turns an address in a line into the caller pseudonym of ADR 0053.
        clock: The time of a line that names none.
        burst: Counts the WAF's findings per caller.
        security: Records the security event of a burst.
    """

    def __init__(
        self,
        source: ProxyLog,
        pseudonyms: ClientPseudonyms,
        clock: Clock,
        burst: WafBurstWatch,
        security: SecurityLog,
    ) -> None:
        """Store the collaborators; nothing is read yet."""
        self._source = source
        self._pseudonyms = pseudonyms
        self._clock = clock
        self._burst = burst
        self._security = security

    @classmethod
    def on_volume(
        cls,
        status_dir: Path,
        key: bytes,
        clock: Clock,
        security: SecurityLog,
        *,
        burst_findings: Callable[[], int],
        burst_period: Callable[[], timedelta],
        max_callers: Callable[[], int],
    ) -> "ProxyLogForwarder":
        """Return the forwarder for the proxy's volume (``PROXY_STATUS_DIR``) and pseudonym key.

        Args:
            status_dir: The proxy's volume.
            key: The key of the caller pseudonyms (ADR 0053).
            clock: The time of a line that names none.
            security: Records the security event of a burst.
            burst_findings: ``waf_burst_findings``, read live.
            burst_period: ``waf_burst_minutes`` as a period, read live.
            max_callers: How many callers the burst watch counts at most, read live.
        """
        burst = WafBurstWatch(burst_findings, burst_period, max_callers=max_callers)
        return cls(FileProxyLog(status_dir), ClientPseudonyms(key), clock, burst, security)

    async def run(self) -> int:
        """Log the lines written since the last run; return how many."""
        try:
            lines = parse_lines(self._source.read_new(), self._pseudonyms, self._clock.now())
        except Exception as exc:  # a broken line must never stop the worker
            log.warning("proxy.log.unreadable", error=type(exc).__name__)
            return 0
        for line in lines:
            self._log(line)
            if line.finding is not None:
                caller = self._burst.observe(line.finding.caller, line.at)
                if caller is not None:
                    await self._raise_burst(caller)
        return len(lines)

    @staticmethod
    def _log(line: ProxyLine) -> None:
        """Log one line at the proxy's level, as a finding, a security or a system line."""
        level = logging.getLevelNamesMapping()[line.level.name]
        at = line.at.isoformat()
        finding = line.finding
        if finding is not None:
            log.log(
                level,
                "proxy.waf.finding",
                rule_id=finding.rule_id,
                waf_action=finding.action,
                phase=finding.phase,
                severity=finding.severity,
                attack=finding.attack,
                score=finding.score,
                part=finding.part,
                path_class=finding.path_class,
                client=finding.caller,
                written_at=at,
            )
        elif line.kind is ProxyLineKind.SECURITY:
            log.log(
                level, "proxy.security", proxy_logger=line.logger, text=line.message, written_at=at
            )
        else:
            log.log(level, "proxy.line", proxy_logger=line.logger, text=line.message, written_at=at)

    async def _raise_burst(self, caller: str) -> None:
        """Record the security event of a burst; a failure is logged, never raised."""
        try:
            await self._security.record(
                WAF_BURST, Outcome.DENIED, reason=MANY_FINDINGS, client=caller
            )
        except Exception as exc:  # the database may be away; the findings are in the log
            log.warning("security_log.failed", error=type(exc).__name__)
