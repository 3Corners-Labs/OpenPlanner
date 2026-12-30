"""The webhook targets: the one home of the addresses and secrets the platforms deliver with."""

import pytest
from pydantic import SecretStr

from app.adapters.webhook_checks import WebhookTargets, webhook_targets
from app.config import Settings
from app.domain.trial_account import no_trial_account
from app.domain.webex_connection import meeting_hosts
from tests.support.domain import make_group


def test_the_targets_follow_the_webhook_base_and_wxcc_needs_its_secret(
    settings: Settings,
) -> None:
    targets = webhook_targets(
        settings.model_copy(
            update={
                "webhook_base_url": "https://hooks.example.nl/",
                "webex_webhook_secret": SecretStr("w" * 32),
                "wxcc_api_base_url": "https://api.wxcc.example",
            }
        )
    )

    assert targets.base == "https://hooks.example.nl"
    assert targets.https
    assert targets.webex_target == "https://hooks.example.nl/webhooks/webex"
    assert targets.wxcc_target is None  # no WxCC secret: the address is disabled
    assert targets.can_test_delivery


def test_an_empty_secret_counts_as_not_set(settings: Settings) -> None:
    targets = webhook_targets(
        settings.model_copy(
            update={
                "webex_webhook_secret": SecretStr(""),
                "wxcc_webhook_secret": SecretStr(""),
                "wxcc_api_base_url": "https://api.wxcc.example",
            }
        )
    )

    assert targets.webex_secret is None
    assert targets.wxcc_secret is None
    assert targets.wxcc_target is None
    assert not targets.can_test_delivery


def test_an_http_base_cannot_be_delivered_to() -> None:
    targets = WebhookTargets("https://webex.example", None, "http://10.0.0.5:8000", "s", None)

    assert not targets.https


def test_the_hosts_are_one_per_account_and_skip_groups_without_one() -> None:
    groups = [
        make_group(id=1, slug="a", video_host_email="host@example.nl"),
        make_group(id=2, slug="b", video_host_email=None),
        make_group(id=3, slug="c", video_host_email="host@example.nl"),
    ]

    assert meeting_hosts(groups, no_trial_account) == ("host@example.nl",)


@pytest.mark.parametrize(
    ("public", "webhook", "portal"),
    [
        ("https://planner.example.nl", "https://hooks.example.nl", "https://planner.example.nl"),
        ("https://planner.example.nl", None, None),
        ("https://planner.example.nl", "", None),
        ("https://planner.example.nl", "https://planner.example.nl/", None),  # the same origin
        (
            "https://planner.example.nl",
            "https://planner.example.nl:8443",
            "https://planner.example.nl",
        ),
    ],
)
def test_the_portals_name_is_asked_only_when_the_webhooks_have_a_name_of_their_own(
    settings: Settings, public: str, webhook: str | None, portal: str | None
) -> None:
    configured = settings.model_copy(
        update={"public_base_url": public, "webhook_base_url": webhook}
    )

    assert webhook_targets(configured).portal_base == portal
