"""The settings the tests run the app on."""

from pathlib import Path

from pydantic import SecretStr

from app.config import Settings


def settings_for(tmp_path: Path) -> Settings:
    """Return settings for an app in ``tmp_path``: test environment, no rate limits, fixed keys."""
    return Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        worker_heartbeat_path=tmp_path / "worker.heartbeat",
        worker_poll_seconds=0.01,
        management_token_key=SecretStr("t" * 32),
        dev_token_key_path=tmp_path / "dev-token.key",
        dev_settings_key_path=tmp_path / "dev-settings.key",
        session_secret=SecretStr("x" * 32),
        rate_limit_enabled=False,
        # The fake identity provider and the login fixtures still send the three legacy claims;
        # the default is ``entitlements`` (ADR 0049 step 4d), so the tests that log in that way
        # pin ``legacy`` here and the ones about the default or the entitlement claim set their
        # own mode (``mode_site``, ``entitled``). A test of the default builds ``Settings()``.
        oidc_claim_mode="legacy",
        # Storage grades (ADR 0040) must not depend on the free space of the test machine.
        storage_low_free_percent=0.002,
        storage_critical_free_percent=0.001,
    )


LOGIN_FORM = {
    "oidc_role_claim": "realm_roles",
    "oidc_organisation_claim": "organisations",
    "oidc_group_claim": "groups",
    "oidc_role_superuser": "op-root",
    "oidc_role_org_admin": "op-org",
    "oidc_role_group_admin": "op-group",
    "oidc_role_auditor": "op-audit",
    "oidc_role_agent": "op-agent",
    "oidc_entitlement_claim": "op_entitlements",
    "oidc_entitlement_prefix": "op-acc",
}
"""A login mapping as the settings page posts it (ADR 0042 §8)."""
