"""What is still not set among the settings a configured feature needs (ADR 0135 point 3)."""

from app.domain.settings_readiness import MAIL_FALLBACK, WEBEX_SERVICE_APP, unfinished
from app.domain.settings_registry import BY_KEY


def _keys(*names: str) -> frozenset[str]:
    return frozenset(names)


def test_nothing_is_listed_for_a_feature_nobody_configured() -> None:
    assert unfinished(_keys(), _keys("mail_from")) == []


def test_a_mail_server_without_a_sender_of_its_own_is_unfinished() -> None:
    found = unfinished(_keys("smtp_host"), _keys("mail_from"))

    assert [(f.feature.key, f.missing) for f in found] == [("mail_fallback", ("mail_from",))]
    assert found[0].feature is MAIL_FALLBACK


def test_a_login_without_its_password_is_unfinished() -> None:
    found = unfinished(_keys("smtp_host", "smtp_username"), _keys())

    assert found[0].missing == ("smtp_password",)


def test_a_finished_mail_fallback_is_not_listed() -> None:
    done = _keys("smtp_host", "mail_from", "smtp_username", "smtp_password")

    assert unfinished(done, _keys()) == []


def test_a_service_app_with_one_value_lists_the_other_two() -> None:
    found = unfinished(_keys("webex_client_id"), _keys())

    assert found[0].feature is WEBEX_SERVICE_APP
    assert found[0].missing == ("webex_client_secret", "webex_refresh_token")


def test_every_missing_setting_is_registered_under_the_topic_of_its_feature() -> None:
    cases = (
        _keys("smtp_host", "smtp_username"),
        _keys("webex_client_id"),
    )
    named = [found for has_value in cases for found in unfinished(has_value, _keys("mail_from"))]

    assert {f.feature for f in named} == {MAIL_FALLBACK, WEBEX_SERVICE_APP}
    for found in named:
        assert all(BY_KEY[key].topic is found.feature.topic for key in found.missing)
        assert found.feature.label_key.startswith("admin.settings.not_set.")
