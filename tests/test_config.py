from datetime import timedelta

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.domain.event_schema import Envelope
from app.domain.settings_registry import BY_KEY
from app.domain.tenancy import TenancyMode
from app.domain.web_transport import BUNDLED_IDP_ADDRESS, BUNDLED_IDP_DISCOVERY_URL
from app.i18n.dates import ClockStyle


def test_defaults_use_sqlite_in_data_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)

    settings = Settings(environment="dev")

    assert settings.database_url == "sqlite+aiosqlite:///data/booking.db"


def test_reads_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://db/booking")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("ENVIRONMENT", "dev")

    settings = Settings()

    assert settings.database_url == "postgresql+asyncpg://db/booking"
    assert settings.log_level == "DEBUG"


def test_clock_times_default_to_24_hours(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TIME_FORMAT", raising=False)

    assert Settings(environment="dev").time_format is ClockStyle.H24


def test_time_format_is_read_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIME_FORMAT", "12h")

    assert Settings(environment="dev").time_format is ClockStyle.H12


def test_rejects_unknown_time_format(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TIME_FORMAT", "am-pm")

    with pytest.raises(ValueError, match="time_format"):
        Settings(environment="dev")


def test_rejects_unknown_log_level(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOG_LEVEL", "chatty")
    monkeypatch.setenv("ENVIRONMENT", "dev")

    with pytest.raises(ValueError, match="log_level"):
        Settings()


def test_production_is_the_default_and_refuses_development_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("ENVIRONMENT", "MANAGEMENT_TOKEN_KEY", "PUBLIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ValueError, match="MANAGEMENT_TOKEN_KEY"):
        Settings()
    with pytest.raises(ValueError, match="https"):
        Settings(management_token_key="k" * 32)  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="SESSION_SECRET"):
        Settings(
            management_token_key="k" * 32,  # type: ignore[arg-type]
            public_base_url="https://afspraak.example.nl",
        )
    production = {
        "management_token_key": "k" * 32,
        "public_base_url": "https://afspraak.example.nl",
        "session_secret": "s" * 32,
    }
    with pytest.raises(ValueError, match="OIDC"):
        Settings(**production, oidc_discovery_url="http://idp.local/.well-known")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="SIMULATOR_ENABLED"):
        Settings(**production, simulator_enabled=True)  # type: ignore[arg-type]
    # ADR 0138 point 3: no installation shared by several controllers until ADR 0138 is built.
    with pytest.raises(ValueError, match="TENANCY_MODE=shared is not allowed in production"):
        Settings(**production, tenancy_mode="shared", hosting_country="NL")  # type: ignore[arg-type]
    assert Settings(**production, tenancy_mode="single").tenancy_mode is TenancyMode.SINGLE  # type: ignore[arg-type]
    # ADR 0137 point 2: the sign-up of evaluation organisations never opens in production.
    with pytest.raises(ValueError, match="EVALUATION_SIGNUP_ENABLED"):
        Settings(**production, evaluation_signup_enabled=True)  # type: ignore[arg-type]
    # ADR 0059: production follows releases, on a superuser's click.
    with pytest.raises(ValueError, match="UPDATE_CHANNEL"):
        Settings(**production, update_channel="rc")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="UPDATE_AUTO_APPLY needs UPDATE_WINDOW"):
        Settings(**production, update_auto_apply=True)  # type: ignore[arg-type]
    # ADR 0116 point 9: with a window, production may update itself.
    windowed = Settings(**production, update_auto_apply=True, update_window="sun 03:00-05:00")  # type: ignore[arg-type]
    assert windowed.update_auto_apply

    settings = Settings(**production)  # type: ignore[arg-type]
    assert settings.environment == "prod"
    assert not settings.simulator_enabled


PRODUCTION = {
    "environment": "prod",
    "management_token_key": "m" * 40,
    "session_secret": "s" * 40,
    "public_base_url": "https://afspraak.example.nl",
}
"""What production needs before anything else is checked."""


@pytest.mark.parametrize(
    ("field", "key"),
    [("oidc_client_secret", "OIDC_CLIENT_SECRET"), ("session_secret", "SESSION_SECRET")],
)
def test_production_refuses_development_placeholder_secrets(field: str, key: str) -> None:
    # .env.example and the dev Keycloak realm share "dev-only-openplanner-admin-secret".
    production = {
        **PRODUCTION,
        "oidc_discovery_url": "https://idp.example.nl/.well-known/openid-configuration",
        "oidc_client_secret": "real-client-secret",
    }
    placeholder = "dev-only-openplanner-admin-secret"
    with pytest.raises(ValidationError, match=key) as refused:
        Settings(**{**production, field: placeholder})  # type: ignore[arg-type]
    assert placeholder not in str(refused.value)

    assert Settings(environment="dev", **{field: placeholder}).environment == "dev"  # type: ignore[arg-type]
    assert Settings(**production).environment == "prod"  # type: ignore[arg-type]


BUNDLED_LOGIN = {
    "oidc_discovery_url": BUNDLED_IDP_DISCOVERY_URL,
    "oidc_issuer": "https://afspraak.example.nl/idp/realms/openplanner",
    "oidc_client_secret": "rendered-client-secret",
}


def test_production_starts_with_the_bundled_provider_on_the_internal_network() -> None:
    """ADR 0125: the default production install (ADR 0106) logs in through the internal hop."""
    settings = Settings(**PRODUCTION, **BUNDLED_LOGIN)  # type: ignore[arg-type]

    assert settings.oidc_discovery_url == BUNDLED_IDP_DISCOVERY_URL
    assert settings.production_problems() == []
    for missing in ("oidc_issuer", "oidc_client_secret"):
        with pytest.raises(ValidationError, match="OIDC needs an https discovery URL"):
            Settings(**PRODUCTION, **{**BUNDLED_LOGIN, missing: None})  # type: ignore[arg-type]
    # Another host, and the name the address replaced (ADR 0125 step 2): both refused.
    for host in ("idp.example.nl", "idp:8080"):
        elsewhere = BUNDLED_IDP_DISCOVERY_URL.replace(f"{BUNDLED_IDP_ADDRESS}:8080", host)
        assert elsewhere != BUNDLED_IDP_DISCOVERY_URL
        with pytest.raises(ValidationError, match="OIDC needs an https discovery URL"):
            Settings(**PRODUCTION, **{**BUNDLED_LOGIN, "oidc_discovery_url": elsewhere})  # type: ignore[arg-type]


def test_a_test_installation_with_the_bundled_provider_lists_no_login_problem() -> None:
    """System status no longer warns about what production now accepts (ADR 0042 §11)."""
    settings = Settings(environment="test", **BUNDLED_LOGIN)  # type: ignore[arg-type]

    assert "oidc_incomplete" not in {p.code for p in settings.production_problems()}


def test_the_simulator_is_off_unless_switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SIMULATOR_ENABLED", raising=False)
    assert not Settings(environment="dev").simulator_enabled
    monkeypatch.setenv("SIMULATOR_ENABLED", "true")
    assert Settings(environment="test").simulator_enabled


def test_the_evaluation_sign_up_is_off_unless_switched_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """ADR 0137 point 2: a demo installation opens the sign-up; nothing else does."""
    monkeypatch.delenv("EVALUATION_SIGNUP_ENABLED", raising=False)
    assert not Settings(environment="test").evaluation_signup_enabled
    monkeypatch.setenv("EVALUATION_SIGNUP_ENABLED", "true")
    assert Settings(environment="test").evaluation_signup_enabled


def test_production_webex_needs_secrets_and_the_encryption_key() -> None:
    with pytest.raises(ValueError, match="WEBEX_CLIENT_SECRET"):
        Settings(**PRODUCTION, webex_client_id="client")  # type: ignore[arg-type]
    configured = Settings(
        **PRODUCTION,  # type: ignore[arg-type]
        webex_client_id="client",
        webex_client_secret="secret",
        webex_refresh_token="refresh",
        settings_encryption_key="e" * 40,
    )
    assert configured.video_configured
    assert not configured.dispatch_configured


def test_webhooks_can_use_their_own_https_base_url() -> None:
    with pytest.raises(ValueError, match="WEBHOOK_BASE_URL"):
        Settings(**PRODUCTION, webhook_base_url="http://tunnel.example.nl")  # type: ignore[arg-type]

    assert Settings(**PRODUCTION).webhook_base == "https://afspraak.example.nl"  # type: ignore[arg-type]
    dev = Settings(
        environment="dev",
        public_base_url="http://127.0.0.1:8000",
        webhook_base_url="https://abc.trycloudflare.com/",
    )
    assert dev.webhook_base == "https://abc.trycloudflare.com"
    assert dev.public_base_url == "http://127.0.0.1:8000"  # OIDC redirect and links unchanged


def test_validation_errors_never_contain_the_input(monkeypatch: pytest.MonkeyPatch) -> None:
    test_pw = "never-in-an-error"  # noqa: S105 - test value
    monkeypatch.setenv("SMTP_HOST", "smtp.example.nl")
    monkeypatch.setenv("SMTP_PORT", "25")
    monkeypatch.setenv("SMTP_STARTTLS", "false")
    monkeypatch.delenv("SMTP_TLS", raising=False)
    monkeypatch.setenv("SMTP_USER", "planner@example.nl")
    monkeypatch.setenv("SMTP_USER_PASSWORD", test_pw)

    with pytest.raises(ValidationError) as caught:
        Settings(environment="dev")

    assert test_pw not in str(caught.value)
    assert test_pw not in repr(caught.value)
    assert "input_value" not in str(caught.value)


def test_update_repository_must_be_owner_and_name() -> None:
    assert Settings(environment="dev", update_repository="acme/open-planner").update_repository
    for bad in ("acme", "acme/x/y", "../etc", "acme/x?y=1"):
        with pytest.raises(ValidationError):
            Settings(environment="dev", update_repository=bad)


def test_storage_limits_must_be_ordered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STORAGE_LOW_FREE_PERCENT", "5")
    monkeypatch.setenv("STORAGE_CRITICAL_FREE_PERCENT", "10")

    with pytest.raises(ValidationError, match="STORAGE_CRITICAL_FREE_PERCENT"):
        Settings(environment="dev")


def test_the_installation_name_and_version_go_into_every_record() -> None:
    # ADR 0040, part 2 (class B): names this installation on a shared log platform.
    settings = Settings(environment="dev", app_version="1.4.0", installation_name="acme-prod")

    assert settings.event_envelope == Envelope("1.4.0", "acme-prod")
    assert Settings(environment="dev").event_envelope == Envelope("", "")


def test_the_installation_name_is_a_plain_token() -> None:
    with pytest.raises(ValidationError):
        Settings(environment="dev", installation_name='prod\n{"x":1}')


@pytest.mark.parametrize("minutes", [0, 1441])
def test_the_security_event_window_has_bounds(minutes: int) -> None:
    # ADR 0034, AU-4 (class C): 1 minute to 1 day, default 15.
    assert Settings(environment="dev").security_event_window_minutes == 15
    with pytest.raises(ValidationError):
        Settings(environment="dev", security_event_window_minutes=minutes)


def test_the_build_commit_must_be_a_git_sha() -> None:
    # ADR 0052: APP_COMMIT is baked in by main.yml; anything else is a broken build.
    assert Settings(environment="dev", app_commit="ce5602a").app_commit == "ce5602a"
    assert Settings(environment="dev").app_commit == ""
    with pytest.raises(ValidationError):
        Settings(environment="dev", app_commit="main; rm -rf /")


def test_each_category_has_its_own_retention() -> None:
    # ADR 0040, part 4 (class C): admin actions 2 years (product owner, 2026-10-29).
    retention = Settings(environment="dev").event_retention

    assert (retention.audit, retention.system) == (timedelta(days=730), timedelta(days=90))
    assert (retention.security, retention.diagnostic) == (timedelta(days=365), timedelta(days=7))
    with pytest.raises(ValidationError):
        Settings(environment="dev", audit_retention_days=364)
    with pytest.raises(ValidationError):
        Settings(environment="dev", diagnostic_mode_hours=73)


def test_a_development_installation_lists_what_production_would_refuse() -> None:
    problems = Settings(
        environment="dev", simulator_enabled=True, evaluation_signup_enabled=True
    ).production_problems()

    assert [p.code for p in problems] == [
        "simulator_enabled",
        "evaluation_signup_enabled",
        "management_token_key",
        "public_base_url",
        "session_secret",
    ]
    assert problems[0].variable == "SIMULATOR_ENABLED"
    assert problems[0].message == "SIMULATOR_ENABLED is not allowed in production"
    # ADR 0137 point 2: System status says production would refuse the open sign-up.
    assert problems[1].variable == "EVALUATION_SIGNUP_ENABLED"
    assert (
        problems[1].message == "EVALUATION_SIGNUP_ENABLED is not allowed in production (ADR 0137)"
    )


def test_single_is_the_default_tenancy_and_the_country_is_not_stated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0138: an installation is one controller's unless the host says otherwise."""
    monkeypatch.delenv("TENANCY_MODE", raising=False)
    monkeypatch.delenv("HOSTING_COUNTRY", raising=False)
    settings = Settings(environment="test")
    assert settings.tenancy_mode is TenancyMode.SINGLE
    assert settings.hosting_country is None
    assert Settings(environment="test", hosting_country="").hosting_country is None
    assert Settings(environment="test", hosting_country="  ").hosting_country is None
    monkeypatch.setenv("TENANCY_MODE", "")
    assert Settings(environment="test").tenancy_mode is TenancyMode.SINGLE
    assert Settings(environment="test", hosting_country=" nl ").hosting_country == "NL"


@pytest.mark.parametrize("country", ["Netherlands", "NLD", "N1", "ZZ"])
def test_a_hosting_country_is_a_two_letter_code(country: str) -> None:
    with pytest.raises(ValidationError, match="HOSTING_COUNTRY"):
        Settings(environment="test", hosting_country=country)


def test_a_shared_test_installation_lists_both_tenancy_conditions() -> None:
    """ADR 0138 points 3 and 21: System status names what production would refuse."""
    problems = Settings(
        environment="test", tenancy_mode=TenancyMode.SHARED, hosting_country="CH"
    ).production_problems()

    tenancy = [p for p in problems if p.variable in ("TENANCY_MODE", "HOSTING_COUNTRY")]
    assert [(p.code, p.variable) for p in tenancy] == [
        ("tenancy_shared_unfinished", "TENANCY_MODE"),
        ("tenancy_hosting_country", "HOSTING_COUNTRY"),
    ]
    inside = Settings(environment="test", tenancy_mode=TenancyMode.SHARED, hosting_country="NL")
    assert "tenancy_hosting_country" not in {p.code for p in inside.production_problems()}
    single = Settings(environment="test", hosting_country="CH").production_problems()
    assert not {p.code for p in single} & {"tenancy_shared_unfinished", "tenancy_hosting_country"}


def test_production_refuses_with_the_first_problem_in_the_same_words() -> None:
    with pytest.raises(ValueError, match="MANAGEMENT_TOKEN_KEY is required in production"):
        Settings(environment="prod")


def test_admin_mfa_is_off_until_the_installation_turns_it_on() -> None:
    settings = Settings(environment="dev")

    assert settings.admin_mfa_required is False
    assert settings.oidc_acr_values == "mfa"
    assert set(settings.oidc_mfa_amr_values.split()) == {"mfa", "otp", "hwk", "swk"}
    assert settings.oidc_mfa_acr_values == ""


def test_web_tls_needs_both_files_or_neither_adr_0091() -> None:
    assert Settings(environment="dev").web_tls_enabled is False
    pair = {"web_tls_cert_file": "/web-tls/c.pem", "web_tls_key_file": "/web-tls/k.pem"}
    assert Settings(environment="dev", **pair).web_tls_enabled is True
    for only in pair:
        with pytest.raises(ValidationError, match="WEB_TLS_CERT_FILE and WEB_TLS_KEY_FILE"):
            Settings(environment="dev", **{only: pair[only]})


def test_an_update_window_or_line_the_code_cannot_read_is_refused() -> None:
    """ADR 0116 point 9: UPDATE_WINDOW and UPDATE_LINE have a format of their own."""
    with pytest.raises(ValueError, match="UPDATE_WINDOW"):
        Settings(environment="dev", update_window="nightly")
    with pytest.raises(ValueError, match="update_line"):
        Settings(environment="dev", update_line="1.4.0")
    assert Settings(environment="dev", update_line="1.4").update_line == "1.4"


@pytest.mark.parametrize(
    "key",
    [
        "proxy_read_header_timeout_seconds",
        "proxy_read_body_timeout_seconds",
        "proxy_write_timeout_seconds",
        "proxy_idle_timeout_seconds",
    ],
)
def test_a_proxy_timeout_below_the_proxys_minimum_is_refused(key: str) -> None:
    """ADR 0129 step 2a: an environment lock below it would make the proxy refuse the document."""
    from app.domain.settings_registry import lookup

    spec = lookup(key)
    assert spec is not None
    minimum = int(spec.minimum or 0)

    with pytest.raises(ValidationError):
        Settings(environment="dev", **{key: minimum - 1})
    assert getattr(Settings(environment="dev", **{key: minimum}), key) == minimum


def test_production_holds_the_call_page_until_the_host_records_point_18() -> None:
    """ADR 0123 point 18: production keeps the switch off until the host records the conditions."""
    with pytest.raises(ValidationError, match="EMBEDDED_CALL_PRODUCTION_ALLOWED"):
        Settings(**PRODUCTION, embedded_call_enabled=True)  # type: ignore[arg-type]

    recorded = Settings(
        **PRODUCTION,  # type: ignore[arg-type]
        embedded_call_enabled=True,
        embedded_call_production_allowed=True,
    )
    assert recorded.embedded_call_enabled
    lab = Settings(environment="test", embedded_call_enabled=True)
    assert lab.embedded_call_enabled
    # System status of a test installation lists it with what production refuses.
    assert "embedded_call_held" in {p.code for p in lab.production_problems()}
    assert recorded.production_problems() == []
    assert not Settings(**PRODUCTION).embedded_call_production_allowed  # type: ignore[arg-type]
    # The host's record, never a portal value: it switches a protection off (ADR 0042).
    assert not BY_KEY["embedded_call_production_allowed"].in_portal


OPERATIONS = {
    "agent_api_enabled": True,
    "operations_client_secret": "ops_" + "a" * 43,
    "operations_client_networks": "198.51.100.0/24",
}


def test_an_operations_client_is_declared_completely_or_not_at_all() -> None:
    """ADR 0159: a secret without usable networks stops the start."""
    declared = Settings(environment="dev", **OPERATIONS).operations_client
    assert declared is not None
    assert declared.networks == ("198.51.100.0/24",)
    assert Settings(environment="dev").operations_client is None


def test_the_emergency_stop_of_the_api_never_stops_the_installation() -> None:
    """ADR 0159: AGENT_API_ENABLED=false while the client is declared must still start."""
    Settings(environment="dev", **{**OPERATIONS, "agent_api_enabled": False})


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"operations_client_secret": "ops_short"}, "OPERATIONS_CLIENT_SECRET must be"),
        ({"operations_client_networks": ""}, "OPERATIONS_CLIENT_NETWORKS"),
        ({"operations_client_networks": "0.0.0.0/0"}, "OPERATIONS_CLIENT_NETWORKS"),
    ],
)
def test_an_incomplete_operations_client_is_refused(change: dict[str, object], named: str) -> None:
    with pytest.raises(ValidationError, match=named) as caught:
        Settings(environment="dev", **{**OPERATIONS, **change})
    assert "ops_" + "a" * 43 not in str(caught.value)
