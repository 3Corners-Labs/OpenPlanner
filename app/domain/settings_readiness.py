"""What is still not set among the settings that a configured feature needs (ADR 0135 point 3).

A feature counts as configured once the operator set one of its values; it is then unfinished
for every value it needs and still lacks. A feature nobody touched is not listed: the list is
a read-only view of existing state, it grants nothing and changes nothing.
"""

from collections.abc import Callable
from dataclasses import dataclass

from app.domain.settings_registry import Topic

__all__ = ["MAIL_FALLBACK", "WEBEX_SERVICE_APP", "Feature", "Unfinished", "unfinished"]


@dataclass(frozen=True)
class Feature:
    """A feature that several settings configure together.

    Attributes:
        key: Stable name; the catalogue key of its label is built from it.
        topic: The topic of the settings screen where its values live (the list links there).
        keys: Every setting of the feature, in the order the list names them.
        missing: Which of those settings a configured feature still lacks, given the keys
            that have a value and the keys still at their code default; ``None`` while the
            feature is not configured.
    """

    key: str
    topic: Topic
    keys: tuple[str, ...]
    missing: Callable[[frozenset[str], frozenset[str]], tuple[str, ...] | None]


@dataclass(frozen=True)
class Unfinished:
    """A configured feature and the settings it still lacks."""

    feature: Feature
    missing: tuple[str, ...]


def _mail(has_value: frozenset[str], at_default: frozenset[str]) -> tuple[str, ...] | None:
    """The fallback mail server needs a sender of its own and, with a login, its password."""
    if "smtp_host" not in has_value:
        return None
    lacking = []
    if "mail_from" in at_default:
        lacking.append("mail_from")
    if "smtp_username" in has_value and "smtp_password" not in has_value:
        lacking.append("smtp_password")
    return tuple(lacking)


def _webex(has_value: frozenset[str], at_default: frozenset[str]) -> tuple[str, ...] | None:
    """The installation's Service App needs its client id, client secret and refresh token."""
    keys = WEBEX_SERVICE_APP.keys
    if not any(key in has_value for key in keys):
        return None
    return tuple(key for key in keys if key not in has_value)


MAIL_FALLBACK = Feature(
    "mail_fallback", Topic.MAIL, ("smtp_host", "mail_from", "smtp_password"), _mail
)
"""The installation's fallback mail server (ADR 0022)."""

WEBEX_SERVICE_APP = Feature(
    "webex_service_app",
    Topic.WEBEX,
    ("webex_client_id", "webex_client_secret", "webex_refresh_token"),
    _webex,
)
"""The installation's Webex Service App (ADR 0017), which an organisation falls back on."""

FEATURES = (MAIL_FALLBACK, WEBEX_SERVICE_APP)


def unfinished(has_value: frozenset[str], at_default: frozenset[str]) -> list[Unfinished]:
    """Return the configured features that still lack a value, in the order of ``FEATURES``.

    Args:
        has_value: Keys of the settings that have a value (a secret counts as set).
        at_default: Keys of the settings still at the code default.
    """
    found = []
    for feature in FEATURES:
        lacking = feature.missing(has_value, at_default)
        if lacking:
            found.append(Unfinished(feature, lacking))
    return found
