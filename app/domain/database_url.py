"""The database URL: its dialect, where the host is, and a form that hides the password.

Pure Python (no SQLAlchemy): ``app/config.py`` and the engine factory both use it, so the rule
"a database on another host needs TLS with the host name checked" (ADR 0143 point 10) has one
home. The URL is a secret, as its password is.
"""

from urllib.parse import SplitResult, unquote_plus, urlsplit

SQLITE = "sqlite"
POSTGRESQL = "postgresql"

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
"""Hosts on this machine: a connection to them does not leave it, so TLS is not required."""

_TLS_PARAMETERS = frozenset({"ssl", "sslmode", "sslrootcert", "sslcert", "sslkey"})
"""Query parameters that would decide TLS from the URL; refused, TLS follows the rule here."""


class DatabaseUrl(str):
    """A database URL whose ``repr`` hides the password.

    It is a ``str`` (the engine reads it as one) and a secret in the registry: only ``repr`` is
    changed, so a settings dump, a traceback or a log line shows ``***`` and never the password.
    """

    def __repr__(self) -> str:
        """Return the URL with the password replaced."""
        return repr(masked(str(self)))

    def get_secret_value(self) -> str:
        """Return the real URL, as ``SecretStr`` does: every other secret has this accessor."""
        return str.__str__(self)


def _split(url: str) -> SplitResult:
    """Split ``url`` the way every check here reads it."""
    return urlsplit(url)


def dialect(url: str) -> str:
    """Return the backend of ``url``: ``sqlite``, ``postgresql``, or the raw scheme if unknown."""
    return _split(url).scheme.partition("+")[0]


def _bare(hostport: str) -> str:
    """Return the host of ``host``, ``host:port`` or ``[ipv6]:port``, lower case."""
    if hostport.startswith("["):
        return hostport[1:].partition("]")[0].lower()
    return hostport.partition(":")[0].lower()


def _hosts(parts: SplitResult) -> list[str]:
    """Return every host the URL names: those of the netloc (comma separated) and ``host=``."""
    _, _, hostport = parts.netloc.rpartition("@")
    named = [_bare(h) for h in hostport.split(",") if h]
    for value in _query(parts).get("host", []):
        named.extend(h for h in value.split(",") if h)
    return named


def is_local(url: str) -> bool:
    """Return whether every host of the database is on this machine (no TLS needed).

    A URL that names several hosts, or a ``host=`` next to the one in the netloc, is local only
    when each of them is, so a second remote host cannot be reached without TLS.
    """
    hosts = _hosts(_split(url))
    # A Unix socket is given as ``host=/var/run/postgresql`` and has no network hop.
    return bool(hosts) and all(h in LOCAL_HOSTS or h.startswith("/") for h in hosts)


def _query(parts: SplitResult) -> dict[str, list[str]]:
    """Return the query of ``parts`` as name to values."""
    found: dict[str, list[str]] = {}
    for pair in parts.query.split("&"):
        if pair:
            name, _, value = pair.partition("=")
            found.setdefault(name.lower(), []).append(value)
    return found


def tls_parameters(url: str) -> list[str]:
    """Return the query parameters of ``url`` that would choose TLS for themselves."""
    return sorted(set(_query(_split(url))) & _TLS_PARAMETERS)


def masked(url: str) -> str:
    """Return ``url`` with every password replaced by ``***``; nothing else changes.

    The password of the user information and a ``password=`` query parameter are both hidden; the
    host part is kept as written, so a URL with several hosts masks like any other.
    """
    parts = _split(url)
    userinfo, at, hostport = parts.netloc.rpartition("@")
    if at and ":" in userinfo:
        userinfo = f"{userinfo.partition(':')[0]}:***"
    query = "&".join(
        f"{pair.partition('=')[0]}=***"
        if unquote_plus(pair.partition("=")[0]).lower() == "password"
        else pair
        for pair in parts.query.split("&")
    )
    netloc = f"{userinfo}{at}{hostport}"
    if netloc == parts.netloc and query == parts.query:
        return url  # nothing to hide: keep the text exactly as written
    return parts._replace(netloc=netloc, query=query).geturl()
