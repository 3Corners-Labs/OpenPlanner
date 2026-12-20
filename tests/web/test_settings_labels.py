"""The settings screens' labels cover the registry and the start-up check (ADR 0042)."""

from pydantic import SecretStr

from app.config import DEV_ONLY_SECRET_PREFIX, Settings
from app.domain.platform_settings import Source
from app.domain.settings_registry import REGISTRY, SettingClass, Topic
from app.web.settings_labels import (
    CLASS_LABELS,
    PROBLEM_LABELS,
    SETTING_LABELS,
    SOURCE_LABELS,
    TOPIC_LABELS,
)


def test_every_portal_setting_has_its_registry_label() -> None:
    assert SETTING_LABELS == {s.key: s.label_key for s in REGISTRY if s.in_portal}


def test_every_topic_source_and_class_has_a_label() -> None:
    assert set(TOPIC_LABELS) == set(Topic)
    assert set(SOURCE_LABELS) == set(Source)
    assert set(CLASS_LABELS) == set(SettingClass)


def test_every_production_problem_has_a_label() -> None:
    everything_wrong = Settings(
        environment="dev",
        database_url="postgresql+asyncpg://openplanner:pw@db.example.nl/openplanner",
        simulator_enabled=True,
        tenancy_mode="shared",  # ADR 0138: refused in production while a step is open
        evaluation_signup_enabled=True,  # ADR 0137: a demo installation only
        update_channel="rc",  # ADR 0067: production follows releases
        update_auto_apply=True,
        webhook_base_url="http://tunnel.example",
        webex_client_id="client",
        oidc_discovery_url="http://idp.example",
        settings_encryption_key=SecretStr(DEV_ONLY_SECRET_PREFIX + "x" * 32),
        embedded_call_enabled=True,  # ADR 0123 point 18: without the host's record
    )

    assert {p.code for p in everything_wrong.production_problems()} == set(PROBLEM_LABELS)
