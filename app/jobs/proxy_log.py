"""Passes the bundled proxy's own log lines on, masked, from the worker (ADR 0129 step 3).

Each round of the worker reads the lines the proxy wrote since the last round
(``ProxyLog.read_new``), keeps of each its time, level, logger and masked message
(``app.domain.proxy_log``), and logs it as ``proxy.line`` (system) or ``proxy.security``
(security) at the proxy's own level. From there the line takes the way of every other line:
the masking processor, stdout and the log destinations of ADR 0085. A failure is logged by the
exception's type and never stops the loop.
"""

import logging
from pathlib import Path

import structlog

from app.adapters.proxy_log import FileProxyLog
from app.domain.client_pseudonym import ClientPseudonyms
from app.domain.ports import Clock, ProxyLog
from app.domain.proxy_log import ProxyLineKind, parse_lines

log = structlog.get_logger()

_LEVELS = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "warning": logging.WARNING,
    "error": logging.ERROR,
    "critical": logging.CRITICAL,
}


class ProxyLogForwarder:
    """Forwards the proxy's new lines to this process's log.

    Args:
        source: The proxy's log file.
        pseudonyms: Turns an address in a line into the caller pseudonym of ADR 0053.
        clock: The time of a line that names none.
    """

    def __init__(self, source: ProxyLog, pseudonyms: ClientPseudonyms, clock: Clock) -> None:
        """Store the collaborators; nothing is read yet."""
        self._source = source
        self._pseudonyms = pseudonyms
        self._clock = clock

    @classmethod
    def on_volume(cls, status_dir: Path, key: bytes, clock: Clock) -> "ProxyLogForwarder":
        """Return the forwarder for the proxy's volume (``PROXY_STATUS_DIR``) and pseudonym key."""
        return cls(FileProxyLog(status_dir), ClientPseudonyms(key), clock)

    def run(self) -> int:
        """Log the lines written since the last run; return how many."""
        try:
            lines = parse_lines(self._source.read_new(), self._pseudonyms, self._clock.now())
        except Exception as exc:  # a broken line must never stop the worker
            log.warning("proxy.log.unreadable", error=type(exc).__name__)
            return 0
        for line in lines:
            level = _LEVELS[line.level]
            at = line.at.isoformat()
            if line.kind is ProxyLineKind.SECURITY:
                log.log(
                    level,
                    "proxy.security",
                    proxy_logger=line.logger,
                    text=line.message,
                    written_at=at,
                )
            else:
                log.log(
                    level, "proxy.line", proxy_logger=line.logger, text=line.message, written_at=at
                )
        return len(lines)
