"""The connection forms' inputs and the refusals linked to them (ADR 0032 point 9, ADR 0131).

A refusal names a domain field: ``contact_center_connection.<name>`` for the contact center,
whose input is ``cc_<name>``, and ``webex_connection.<name>`` for the organisation's Webex
connection, whose input is ``wx_<name>``. Both check one Service App's fields by one rule
(``contact_center.check_service_app``), so one table of messages serves both prefixes.
``forms`` reads the two maps, so a refusal is linked to its input through ``aria-describedby``
with a message that says what to change.
"""

from collections.abc import Mapping

from app.domain.contact_center import CONNECTION_FIELD
from app.domain.webex_connection import WEBEX_FIELD

_SHARED: Mapping[str, str] = {
    "api_base_url": "admin.form.error.cc_api_base_url",
    "client_id": "admin.form.error.cc_client_id",
    "client_secret": "admin.form.error.cc_secret",  # nosec B105 - an i18n key
    "refresh_token": "admin.form.error.cc_secret",  # nosec B105 - an i18n key
}
"""A Service App's input → the message shown when its shape is refused."""

_OWN: Mapping[str, Mapping[str, tuple[str, str]]] = {
    CONNECTION_FIELD: {
        "allowed_networks": ("cc_allowed_networks", "admin.form.error.cc_allowed_networks"),
        "webex_connection": ("cc_kind", "admin.form.error.cc_webex_needed"),
    },
    WEBEX_FIELD: {
        "missing_client_secret": ("wx_client_secret", "admin.form.error.wx_secret_needed"),
        "missing_refresh_token": ("wx_refresh_token", "admin.form.error.wx_secret_needed"),
        "secrets_again": ("wx_client_secret", "admin.form.error.wx_secrets_again"),
    },
}
"""Refusals of one form only: the domain field → its input and its message."""

_INPUT_PREFIX = {CONNECTION_FIELD: "cc_", WEBEX_FIELD: "wx_"}

CONNECTION_TARGETS: Mapping[str, str] = {
    **{f"{p}{n}": f"{i}{n}" for p, i in _INPUT_PREFIX.items() for n in _SHARED},
    **{f"{p}{n}": target for p, own in _OWN.items() for n, (target, _) in own.items()},
}
"""Refused domain field → the input it is shown at."""
CONNECTION_MESSAGES: Mapping[str, str] = {
    **{f"{p}{n}": key for p in _INPUT_PREFIX for n, key in _SHARED.items()},
    **{f"{p}{n}": key for p, own in _OWN.items() for n, (_, key) in own.items()},
}
"""Refused domain field → the message shown at its input."""
