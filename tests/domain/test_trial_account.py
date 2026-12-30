"""The account that holds an organisation's trial calls (ADR 0164)."""

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.domain.platform_settings import usable
from app.domain.settings_registry import BY_KEY
from app.domain.trial_account import (
    TrialAccount,
    no_trial_account,
    trial_account,
    valid_trial_host,
    valid_trial_site,
)
from app.domain.webex_connection import meeting_hosts
from tests.support.domain import make_group


def _settings(**values: object) -> Settings:
    return Settings(environment="dev", **values)


def test_the_account_is_what_the_two_settings_name() -> None:
    both = _settings(trial_call_host_email="t@example.nl", trial_call_site="trial.webex.com")

    assert trial_account(both) == TrialAccount("t@example.nl", "trial.webex.com")
    assert trial_account(_settings(trial_call_host_email="t@example.nl")) == TrialAccount(
        "t@example.nl"
    )
    assert trial_account(_settings(trial_call_site="trial.webex.com")) is None
    assert trial_account(_settings(trial_call_host_email="", trial_call_site="")) is None
    assert no_trial_account(1) is None


@pytest.mark.parametrize("value", ["", "a@example.nl", "a+trial@example.nl"])
def test_a_host_is_an_email_address(value: str) -> None:
    assert valid_trial_host(value)


@pytest.mark.parametrize("value", ["host", "a b@example.nl", "a@example.nl\n", "a@" + "b" * 300])
def test_another_host_is_refused(value: str) -> None:
    assert not valid_trial_host(value)


@pytest.mark.parametrize("value", ["", "trial.webex.com", "acme-1.my.webex.com"])
def test_a_site_is_a_host_name_of_the_platform(value: str) -> None:
    assert valid_trial_site(value)


@pytest.mark.parametrize(
    "value",
    [
        "https://trial.webex.com",
        "trial.webex.com/x",
        "Trial.webex.com",
        "webex.com",
        "trial.webex.com.example.nl",
        "trialwebex.com",
        "-a.webex.com",
        "trial.webex.com\n",
    ],
)
def test_another_site_is_refused_in_the_portal_and_the_environment(value: str) -> None:
    assert not usable(BY_KEY["trial_call_site"], value)
    with pytest.raises(ValidationError):
        _settings(trial_call_site=value)


def test_the_trial_accounts_meetings_need_webhooks_while_a_group_offers_a_trial_call() -> None:
    group = make_group(id=1, organisation_id=7, slug="balie", video_host_email="host@example.nl")
    off = make_group(
        id=2,
        organisation_id=8,
        slug="uit",
        video_host_email="other@example.nl",
        trial_call_enabled=False,
    )

    def account_of(organisation_id: int) -> TrialAccount:
        return TrialAccount(f"Trial{organisation_id}@example.nl")

    assert meeting_hosts([group, off], account_of) == (
        "host@example.nl",
        "other@example.nl",
        "trial7@example.nl",
    )
    assert meeting_hosts([group], no_trial_account) == ("host@example.nl",)
