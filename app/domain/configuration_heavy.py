"""Which changes of a configuration document wait for approval (ADR 0162 step 4).

A document reaches the same objects as the portal's screens, so the same changes wait: who
watches, who logs in, what a machine may do. Taking access away does not wait there either.
"""

from collections.abc import Iterable

from app.domain.configuration_changes import Change, ChangeAction
from app.domain.configuration_v1_names import (
    API_CLIENT_KIND,
    API_SETTINGS_KIND,
    LOG_DESTINATION_KIND,
    ORGANISATION_ALERT_TARGET_KIND,
    ORGANISATION_KIND,
    PLATFORM_ALERT_TARGET_KIND,
    PLATFORM_SECRET_KIND,
    PLATFORM_SETTING_KIND,
    PROVIDER_DOMAIN_KIND,
    PROVIDER_KEY_KIND,
    PROVIDER_KIND,
)
from app.domain.login_mapping import LOGIN_KEYS
from app.domain.settings_registry import is_mail_route

_ALWAYS = (LOG_DESTINATION_KIND, PROVIDER_KEY_KIND, PROVIDER_DOMAIN_KIND)
_TARGETS = (PLATFORM_ALERT_TARGET_KIND, ORGANISATION_ALERT_TARGET_KIND)


def heavy(changes: Iterable[Change]) -> list[Change]:
    """Return the changes that wait for approval."""
    return [change for change in changes if _is_heavy(change)]


def _is_heavy(change: Change) -> bool:
    """Whether one change is a heavy one."""
    deleted = change.action is ChangeAction.DELETE
    only_off = change.fields == ("enabled",) and change.values.get("enabled") is False
    if change.kind in _ALWAYS:
        return True
    if change.kind == PROVIDER_KIND:
        return deleted or not only_off
    if change.kind == API_CLIENT_KIND:
        return not deleted and not only_off
    if change.kind in _TARGETS:
        return change.action is not ChangeAction.CREATE
    if change.kind == ORGANISATION_KIND:
        return deleted
    if change.kind == API_SETTINGS_KIND:
        return "enabled" in change.fields and change.values.get("enabled") is True
    if change.kind == PLATFORM_SECRET_KIND:
        return is_mail_route(change.key[0])
    return change.kind == PLATFORM_SETTING_KIND and (
        change.key[0] in LOGIN_KEYS or is_mail_route(change.key[0])
    )
