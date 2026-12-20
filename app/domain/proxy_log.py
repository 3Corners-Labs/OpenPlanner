"""The bundled proxy's own log lines, read and masked for OpenPlanner's logging (ADR 0129 step 3).

The proxy writes its own lines as JSON to its volume (``proxy-status``): Caddy's runtime log
(start, reload, certificates, refusals; never an access log, there is none) and the lines of its
entrypoint. Neither format is ours, so a line is never passed on as written. Of each line only
four things are kept, and the message is masked first:

    {"level":"error","ts":1766190000.1,"logger":"tls.obtain","msg":"could not get
     certificate from 203.0.113.9:443","error":"...","request":{"uri":"/m/<token>"}}
        ─► ProxyLine(at, "error", "tls.obtain", "could not get certificate from
                     caller:3f9a…")

* the time (``ts``), the level (``level``, mapped onto ``LEVELS``) and the logger, a dotted
  name of at most 64 characters from a closed alphabet;
* the message (``msg``, with ``error`` after it when present), where an IP address becomes the
  caller pseudonym of ADR 0053, a URL becomes ``<url>``, everything from a ``/`` (or ``%2F``) to the
  next space becomes ``<path>``, also inside a word (``host/m/x``, ``map[uri:/m/x]``), and any run
  of 20 or more letters, digits, ``-`` or ``_`` becomes ``<token>``, so no token survives;
  control characters go and the text is cut at ``MESSAGE_MAX`` characters.

Every other field (request, headers, uri, remote address) is dropped unread. A line that is no
JSON object, or has no message, is skipped. Pure: the worker forwards the lines and System status
shows the last of them; both read the volume through ``ProxyLog``.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from app.domain import networks
from app.domain.audit import Level
from app.domain.client_pseudonym import ClientPseudonyms

LOG_NAME = "proxy.log"
"""The file on ``proxy-status`` the proxy writes its lines to."""

MESSAGE_MAX = 300
"""The longest message kept, in characters: a parsing guard, not a tuning value."""

LINE_MAX = 16 * 1024
"""A longer line is not one of the proxy's and is skipped: a parsing guard."""

_LOGGER = re.compile(r"[a-z0-9_.\-]{1,64}")
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.\-]*://\S*")
_PATH = re.compile(r"(?:/|%2[Ff])\S*")
_TOKEN = re.compile(r"[A-Za-z0-9_\-]{20,}")
_IPV6 = re.compile(
    r"\[?((?:[0-9A-Fa-f]{0,4}:){2,7}(?:\d{1,3}(?:\.\d{1,3}){3}|[0-9A-Fa-f]{1,4})?)"
    r"(?:%[\w.]+)?\]?(?::\d{1,5})?"
)
_IPV4 = re.compile(r"(?<!\d)(?<!\d\.)(\d{1,3}(?:\.\d{1,3}){3})(?::\d{1,5})?(?!\d|\.\d)")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")

_LEVELS = {
    "debug": Level.DEBUG,
    "info": Level.INFO,
    "warn": Level.WARNING,
    "warning": Level.WARNING,
    "error": Level.ERROR,
    "panic": Level.CRITICAL,
    "fatal": Level.CRITICAL,
}
"""Caddy's levels (zap) and the entrypoint's, onto the log levels of ADR 0040."""

SECURITY_LOGGERS = ("tls.handshake", "http.stdlib", "http.handlers.waf", "proxy.refused")
"""Loggers whose lines are security events, by prefix; the rest are system events."""


class ProxyLineKind(StrEnum):
    """Which log a line goes to (ADR 0129 point 4: the system and security logs)."""

    SYSTEM = "system"
    SECURITY = "security"


@dataclass(frozen=True)
class ProxyLine:
    """One line of the proxy, masked.

    Attributes:
        at: When the proxy wrote it (UTC); the time of reading when the line had none.
        level: Its level (ADR 0040).
        logger: The proxy's logger that wrote it, e.g. ``tls.obtain`` or ``entrypoint``.
        message: The masked message.
    """

    at: datetime
    level: Level
    logger: str
    message: str

    @property
    def kind(self) -> ProxyLineKind:
        """Whether the line belongs in the security log or the system log."""
        if self.logger.startswith(SECURITY_LOGGERS):
            return ProxyLineKind.SECURITY
        return ProxyLineKind.SYSTEM


def mask(text: str, pseudonyms: ClientPseudonyms) -> str:
    """Return ``text`` without URLs, paths, addresses in clear or control characters, cut short."""
    text = _CONTROL.sub(" ", text)
    text = _URL.sub("<url>", text)
    text = _PATH.sub("<path>", text)
    text = _TOKEN.sub("<token>", text)
    text = _IPV6.sub(lambda found: _pseudonym(found, pseudonyms), text)
    text = _IPV4.sub(lambda found: _pseudonym(found, pseudonyms), text)
    text = " ".join(text.split())
    return text if len(text) <= MESSAGE_MAX else text[: MESSAGE_MAX - 1] + "…"


def _pseudonym(found: re.Match[str], pseudonyms: ClientPseudonyms) -> str:
    """Return ``caller:<pseudonym>`` for a found address (port and brackets dropped).

    A match that is no address stays as written. One that starts with the colon of the word
    before it (``error:2001:db8::7``) is tried without that colon, which stays.
    """
    host = found.group(1)
    if networks.address_of(host) is not None:
        return f"caller:{pseudonyms.of(host)}"
    if host.startswith(":") and not host.startswith("::"):
        rest = host[1:]
        if networks.address_of(rest) is not None:
            return f":caller:{pseudonyms.of(rest)}"
    return found.group(0)


def parse_line(text: str, pseudonyms: ClientPseudonyms, now: datetime) -> ProxyLine | None:
    """Return the masked line of ``text``, or ``None`` when it is not a line of the proxy."""
    if len(text) > LINE_MAX:
        return None
    try:
        found = json.loads(text)
    except ValueError:
        return None
    if not isinstance(found, dict):
        return None
    message = found.get("msg")
    if not isinstance(message, str) or not message.strip():
        return None
    error = found.get("error")
    if isinstance(error, str) and error.strip():
        message = f"{message}: {error}"
    logger = found.get("logger")
    logger = logger if isinstance(logger, str) and _LOGGER.fullmatch(logger) else "caddy"
    level = _LEVELS.get(str(found.get("level", "")).lower(), Level.INFO)
    return ProxyLine(_time(found.get("ts"), now), level, logger, mask(message, pseudonyms))


def _time(value: object, now: datetime) -> datetime:
    """Return the line's time from Caddy's seconds since the epoch, else ``now``."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return now
    try:
        return datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError):
        return now


def parse_lines(texts: list[str], pseudonyms: ClientPseudonyms, now: datetime) -> list[ProxyLine]:
    """Return the masked lines of ``texts`` that are the proxy's, in their order."""
    return [line for text in texts if (line := parse_line(text, pseudonyms, now)) is not None]
