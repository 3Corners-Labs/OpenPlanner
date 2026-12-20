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

A finding of the WAF (step 4) arrives already reduced by the proxy's log encoder
(``deploy/proxy/waflog``): message ``WAF finding`` with the rule, the action and the classes as
fields, never the request. Those fields are read again here, each against its closed list or
form, into a ``WafFinding``; the address becomes the caller pseudonym. A field that breaks its
form is left out, so a line of another shape can never carry more than these words:

    {"logger":"http.handlers.waf","msg":"WAF finding","rule_id":942100,"action":"warned",
     "severity":"critical","attack":"sqli","part":"arguments","path_class":"booking-page",
     "client_ip":"203.0.113.9"}
        ─► WafFinding(942100, "warned", None, "critical", "sqli", None, "arguments",
                      "booking-page", "3f9a…")
"""

import json
import math
import re
from dataclasses import dataclass, field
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

WAF_LOGGER = "http.handlers.waf"
"""The logger of the proxy's WAF (coraza-caddy's module ID)."""

FINDING_MESSAGE = "WAF finding"
"""The message of a finding as the proxy's log encoder writes it (``deploy/proxy/waflog``)."""

SECURITY_LOGGERS = ("tls.handshake", "http.stdlib", WAF_LOGGER, "proxy.refused")
"""Loggers whose lines are security events, by prefix; the rest are system events."""

_ATTACK = re.compile(r"[a-z0-9-]{1,40}")
_RULE_MAX = 999_999_999
_SCORE_MAX = 999_999


class ProxyLineKind(StrEnum):
    """Which log a line goes to (ADR 0129 point 4: the system and security logs)."""

    SYSTEM = "system"
    SECURITY = "security"


# The closed lists of a finding, as the proxy's encoder writes them (deploy/proxy/waflog);
# tests/domain/test_proxy_log.py checks that both name the same values.


class WafAction(StrEnum):
    """What the WAF did with the request."""

    WARNED = "warned"
    """A rule matched; in block mode also every rule that adds to a block."""
    BLOCKED = "blocked"
    """The request was refused (in block mode, by the anomaly evaluation)."""
    ALLOWED = "allowed"
    REDIRECTED = "redirected"


class WafSeverity(StrEnum):
    """The rule's severity, as the Core Rule Set names it."""

    EMERGENCY = "emergency"
    ALERT = "alert"
    CRITICAL = "critical"
    ERROR = "error"
    WARNING = "warning"
    NOTICE = "notice"
    INFO = "info"
    DEBUG = "debug"


class WafPart(StrEnum):
    """The part of the request a rule matched in; never its value."""

    ARGUMENTS = "arguments"
    HEADERS = "headers"
    COOKIES = "cookies"
    URI = "uri"
    BODY = "body"


class PathClass(StrEnum):
    """The class of the request's path, from its first segment; never the path."""

    PORTAL = "portal"
    LOGIN = "login"
    BOOKING_PAGE = "booking-page"
    BOOKING_MANAGEMENT = "booking-management"
    API = "api"
    WEBHOOK = "webhook"
    STATIC = "static"
    OTHER = "other"


@dataclass(frozen=True)
class WafFinding:
    """One finding of the proxy's WAF: the rule and the classes, never the request.

    Attributes:
        rule_id: The rule that matched (a Core Rule Set or an own exclusion id).
        action: What the WAF did with the request.
        phase: The phase of a block (1 headers, 2 body); ``None`` for a warning.
        severity: The rule's severity, if it named one.
        attack: The rule's attack class (``sqli``, ``xss``, ``rce``, ``lfi``, ``protocol``,
            ``reputation-scanner``, ``anomaly-evaluation``, …), if it named one.
        score: The anomaly score, on the rule that adds the scores up.
        part: The part of the request it matched in, if the rule said.
        path_class: The class of the request's path.
        caller: The caller pseudonym of ADR 0053; ``unknown`` without an address.
    """

    rule_id: int
    action: WafAction
    phase: int | None
    severity: WafSeverity | None
    attack: str | None
    score: int | None
    part: WafPart | None
    path_class: PathClass
    caller: str


@dataclass(frozen=True)
class ProxyLine:
    """One line of the proxy, masked.

    Attributes:
        at: When the proxy wrote it (UTC); the time of reading when the line had none.
        level: Its level (ADR 0040).
        logger: The proxy's logger that wrote it, e.g. ``tls.obtain`` or ``entrypoint``.
        message: The masked message; for a WAF finding a sentence of its fields.
        finding: The WAF's finding, when the line is one (step 4).
    """

    at: datetime
    level: Level
    logger: str
    message: str
    finding: WafFinding | None = field(default=None)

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
    logger = found.get("logger")
    logger = logger if isinstance(logger, str) and _LOGGER.fullmatch(logger) else "caddy"
    level = _LEVELS.get(str(found.get("level", "")).lower(), Level.INFO)
    at = _time(found.get("ts"), now)
    # A child of the WAF's logger is the WAF, as the encoder reads it (waflog.go, EncodeEntry).
    # A finding is read from its closed fields alone, so an error text beside them changes
    # nothing.
    waf = logger == WAF_LOGGER or logger.startswith(f"{WAF_LOGGER}.")
    if waf and message == FINDING_MESSAGE:
        finding = waf_finding(found, pseudonyms)
        if finding is not None:
            return ProxyLine(at, level, logger, describe(finding), finding)
    error = found.get("error")
    if isinstance(error, str) and error.strip():
        message = f"{message}: {error}"
    return ProxyLine(at, level, logger, mask(message, pseudonyms))


def waf_finding(found: dict[str, object], pseudonyms: ClientPseudonyms) -> WafFinding | None:
    """Return the WAF finding of a line's fields; ``None`` without a rule id or an action.

    Every field is checked against its closed list or form; an optional one that breaks it is
    left out. Without a known action the line is no finding and is masked like any other.
    """
    rule_id = _number(found.get("rule_id"), _RULE_MAX)
    action = _member(found.get("action"), WafAction)
    if not rule_id or action is None:
        return None
    phase = _number(found.get("phase"), 5)
    attack = found.get("attack")
    address = found.get("client_ip")
    return WafFinding(
        rule_id,
        action,
        phase or None,
        _member(found.get("severity"), WafSeverity),
        attack if isinstance(attack, str) and _ATTACK.fullmatch(attack) else None,
        _number(found.get("score"), _SCORE_MAX),
        _member(found.get("part"), WafPart),
        _member(found.get("path_class"), PathClass) or PathClass.OTHER,
        pseudonyms.of(address if isinstance(address, str) else None),
    )


def describe(finding: WafFinding) -> str:
    """Return the finding as one line of words and numbers for the logs and System status."""
    rule = f"rule {finding.rule_id}"
    kinds = ", ".join(k for k in (finding.attack, finding.severity) if k)
    text = f"WAF {finding.action} a request to {finding.path_class}: {rule}"
    if kinds:
        text += f" ({kinds})"
    if finding.part:
        text += f" in {finding.part}"
    if finding.phase:
        text += f", phase {finding.phase}"
    if finding.score is not None:
        text += f", score {finding.score}"
    return f"{text}, caller:{finding.caller}"


def _number(value: object, maximum: int) -> int | None:
    """Return ``value`` when it is a whole number from 0 to ``maximum``, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not math.isfinite(value) or value != int(value) or not 0 <= value <= maximum:
        return None
    return int(value)


def _member[E: StrEnum](value: object, kind: type[E]) -> E | None:
    """Return the member of ``kind`` that ``value`` names, else ``None``."""
    if not isinstance(value, str):
        return None
    try:
        return kind(value)
    except ValueError:
        return None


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
