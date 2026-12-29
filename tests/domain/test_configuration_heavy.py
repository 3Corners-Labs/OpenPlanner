"""Which changes of a configuration document wait for approval (ADR 0162 step 4)."""

from collections.abc import Mapping

import pytest

from app.domain.configuration_changes import Change, ChangeAction
from app.domain.configuration_heavy import heavy
from app.domain.configuration_v1_platform import editable_setting
from app.domain.held_changes import MODE_KEY, WAIT_KEY

CREATE, UPDATE, DELETE = ChangeAction.CREATE, ChangeAction.UPDATE, ChangeAction.DELETE
OFF, ON = {"enabled": False}, {"enabled": True}


def change(
    kind: str, action: ChangeAction, values: Mapping[str, object] | None = None, key: str = "x"
) -> Change:
    held = dict(values or {})
    return Change(
        action=action,
        kind=kind,
        path="",
        address=(key,),
        key=(key,),
        fields=tuple(held),
        values=held,
    )


@pytest.mark.parametrize(
    ("made", "waits"),
    [
        (change("log_destination", CREATE), True),
        (change("log_destination", UPDATE, OFF), True),
        (change("log_destination", DELETE), True),
        (change("identity_provider", CREATE), True),
        (change("identity_provider", UPDATE, OFF), False),
        (change("identity_provider", UPDATE, {**OFF, "name": "x"}), True),
        (change("identity_provider", DELETE), True),
        (change("api_client", UPDATE, OFF), False),
        (change("api_client", UPDATE, ON), True),
        (change("api_client", DELETE), False),
        (change("platform_alert_target", CREATE), False),
        (change("platform_alert_target", DELETE), True),
        (change("organisation_alert_target", UPDATE, {"min_level": "outage"}), True),
        (change("organisation", UPDATE, {"name": "x"}), False),
        (change("organisation", DELETE), True),
        (change("api_settings", UPDATE, ON), True),
        (change("api_settings", UPDATE, OFF), False),
        (change("platform_setting", UPDATE, {"value": "x"}, "oidc_role_superuser"), True),
        (change("platform_setting", UPDATE, {"value": 3}, "audit_retention_days"), False),
        (change("platform_setting", UPDATE, {"value": "x"}, "smtp_host"), True),
        (change("platform_secret", UPDATE, {"value": "x"}, "smtp_password"), True),
        (change("platform_secret", UPDATE, {"value": "x"}, "webex_bot_token"), False),
        (change("group", DELETE), False),
    ],
)
def test_what_waits_in_the_portal_waits_in_a_document(made: Change, waits: bool) -> None:
    assert bool(heavy([made])) is waits


def test_a_document_never_chooses_who_approves() -> None:
    assert editable_setting(MODE_KEY) is None
    assert editable_setting(WAIT_KEY) is None
