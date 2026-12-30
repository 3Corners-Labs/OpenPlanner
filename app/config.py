"""Application settings, read from the environment only.

A bootstrap secret ``X`` may instead come from the file that ``X_FILE`` names (ADR 0042 §9),
so Docker secrets, Kubernetes secrets and secret-store sidecars work without an env file.
"""

import os
import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Annotated, Any, Literal

from limits.storage import SCHEMES  # type: ignore[attr-defined]  # exported at runtime, not typed
from pydantic import (
    AliasChoices,
    Field,
    PlainSerializer,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.fields import FieldInfo
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from app.domain.calls import JOIN_CLOSES_AFTER_MINUTES
from app.domain.connection_health import HealthPolicy
from app.domain.database_url import POSTGRESQL, DatabaseUrl, dialect, masked, tls_parameters
from app.domain.event_schema import Envelope
from app.domain.held_change_service import ApprovalPolicy
from app.domain.login_mapping import LOGIN_KEYS
from app.domain.operations_client import Declaration, declaration_of
from app.domain.privacy_statement import valid_privacy_url
from app.domain.proxy_settings import MAX_NETWORKS, valid_networks
from app.domain.settings_registry import PHONE_REGIONS, REGISTRY, SettingClass
from app.domain.source_networks import MAX_WEBHOOK_NETWORKS, valid_source_networks
from app.domain.staff_directory import ADMIN_URL_PATTERN
from app.domain.system_log import EventRetention
from app.domain.tenancy import OPEN_STEPS, TenancyMode, hosting_allows_shared
from app.domain.trial_account import valid_trial_host, valid_trial_site
from app.domain.update_policy import valid_line, valid_window
from app.domain.updates import valid_release
from app.domain.user_names import DEFAULT_SUFFIX, valid_suffix
from app.domain.web_transport import bundled_idp_hop
from app.i18n.dates import ClockStyle

LogLevel = Literal["TRACE", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

AGENT_API_PREFIX = "/api/agent/v1"
"""Where the machine API for contact-center bots is mounted (ADR 0023)."""

SMTPS_PORT = 465
"""Mail submission over implicit TLS (RFC 8314); STARTTLS is never offered there."""

DEV_ONLY_SECRET_PREFIX = "dev-only-"  # noqa: S105  # nosec B105 - a public prefix
"""Marks the placeholder secrets in the repository (``.env.example``, the dev Keycloak realm).

They are public, so production refuses any secret that starts with it.
"""

_REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


def environment() -> dict[str, str]:
    """Return a copy of the process environment, for reporting where a setting came from.

    The only other place that reads the environment; ``settings list`` uses it (ADR 0042 §10).
    """
    return dict(os.environ)


FILE_SECRETS: tuple[str, ...] = tuple(
    spec.key
    for spec in REGISTRY
    if spec.secret and spec.class_ in (SettingClass.BOOTSTRAP, SettingClass.DEPLOYMENT)
)
"""Secrets that ``X_FILE`` may supply: the class A and B secrets of the registry (§9)."""

MIN_PREVIOUS_KEY_BYTES = 32
"""The least a previous key may hold (ADR 0094), as for the current key."""

_PRIVATE_MODE = 0o077
"""Permission bits for group and others: the bits the check looks at (``_OWN_GROUP_READ`` aside)."""

_OWN_GROUP_READ = 0o040
"""Group-read, accepted when the file's group is the process's own (a Kubernetes Secret volume).

With ``fsGroup`` the kubelet adds group-read to every file of a Secret volume and gives it
to that group, whatever ``defaultMode`` asks; the chart sets ``runAsGroup`` to the same
group, which in the pod is the application's alone (ADR 0114). Whether a host gives that
group to other accounts cannot be seen from inside a container; the runbook says it must not.
"""


def _lower(environ: dict[str, str]) -> dict[str, str]:
    """Return the environment with lower-case names (pydantic-settings ignores case)."""
    return {name.lower(): value for name, value in environ.items()}


def _read_secret_file(name: str, path: Path) -> str:
    """Return a secret file's contents without the trailing newline; refuse missing or empty.

    Messages name the variable only: neither the path nor the contents reach a log.
    """
    variable = f"{name.upper()}_FILE"
    try:
        value = path.read_text(encoding="utf-8").removesuffix("\n").removesuffix("\r")
    except (OSError, UnicodeDecodeError):
        raise ValueError(f"{variable} names no readable file") from None
    if not value:
        raise ValueError(f"{variable} is empty")
    return value


def _readable_by_others(path: Path) -> bool:
    """Return whether a user other than the process's own user or group may read ``path``.

    Raises:
        OSError: The file cannot be inspected.
    """
    info = path.stat()
    own_group = os.getegid() if hasattr(os, "getegid") else None  # absent on Windows
    allowed = _OWN_GROUP_READ if info.st_gid == own_group else 0
    return bool(info.st_mode & _PRIVATE_MODE & ~allowed)


def loose_secret_files(environ: dict[str, str]) -> list[str]:
    """Return the ``X_FILE`` variables whose file others may read, for a warning at start-up."""
    env = _lower(environ)
    loose: list[str] = []
    for name in FILE_SECRETS:
        path = env.get(f"{name}_file")
        try:
            if path is not None and _readable_by_others(Path(path)):
                loose.append(f"{name.upper()}_FILE")
        except OSError:
            continue
    return loose


class _SecretFiles(PydanticBaseSettingsSource):
    """Settings source for ``X_FILE`` (ADR 0042 §9): no ``secrets_dir`` and no implicit names."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        """Unused: ``__call__`` reads every file secret at once."""
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        """Return the secrets whose ``X_FILE`` is set; refuse ``X`` and ``X_FILE`` together."""
        env = _lower(dict(os.environ))
        values: dict[str, Any] = {}
        for name in FILE_SECRETS:
            path = env.get(f"{name}_file")
            if path is None:
                continue
            if name in env:
                raise ValueError(f"{name.upper()} and {name.upper()}_FILE are both set; set one")
            values[name] = _read_secret_file(name, Path(path))
        return values


CALL_PAGE_HELD = (
    "EMBEDDED_CALL_ENABLED needs EMBEDDED_CALL_PRODUCTION_ALLOWED in production (ADR 0123 point 18)"
)
"""The hold of ADR 0123 point 18, in the start-up check's words."""


@dataclass(frozen=True)
class ProductionProblem:
    """One reason production refuses to start, with a stable code for the portal's text.

    Attributes:
        code: Stable identifier; *System status* shows ``admin.settings.problem.<code>``.
        variable: The environment variable to fix.
        message: The start-up check's own words (English, for the operator's log).
    """

    code: str
    variable: str
    message: str


class Settings(BaseSettings):
    """Typed configuration. Each field maps to the upper-case environment variable.

    Secrets never get defaults here; they come from the environment or the secret store.
    ``.env.example`` lists every variable with a placeholder.

    Secure by default: ``ENVIRONMENT`` defaults to ``prod``, which requires
    ``MANAGEMENT_TOKEN_KEY`` and an ``https`` ``PUBLIC_BASE_URL``. Development sets
    ``ENVIRONMENT=dev`` explicitly (``.env.example``).
    """

    # Validation error messages never echo the input: it holds the secrets from the environment.
    # ``errors()`` still returns it; callers that inspect errors pass ``include_input=False``.
    model_config = SettingsConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Read ``X_FILE`` next to the environment; arguments still win (tests)."""
        return (init_settings, _SecretFiles(settings_cls), env_settings, dotenv_settings)

    environment: Literal["dev", "test", "prod"] = "prod"
    # The URL carries the password of an external database, so it is a secret (class A, also as
    # DATABASE_URL_FILE; ADR 0143 point 10). ``DatabaseUrl`` is a ``str`` whose repr hides it.
    database_url: Annotated[DatabaseUrl, PlainSerializer(masked, when_used="always")] = DatabaseUrl(
        "sqlite+aiosqlite:///data/booking.db"
    )
    # ADR 0143 step 2 (class B): the CA that signs the database host's certificate (TLS is
    # always on, host name checked, for a database on another machine); empty uses the system's.
    database_ssl_root_cert: Path | None = None
    # ADR 0143 step 2 (class B): connections kept open per process, tied to the database's limit.
    database_pool_size: int = Field(default=10, ge=1, le=100)
    # ADR 0143 step 2 (class C): how long a writer waits for the write lock, and how long a
    # statement or an open transaction may run on PostgreSQL before the server ends it.
    database_lock_timeout_ms: int = Field(default=5000, ge=1000, le=60000)
    database_statement_timeout_s: int = Field(default=30, ge=5, le=300)
    database_idle_in_transaction_timeout_s: int = Field(default=60, ge=10, le=600)
    log_level: LogLevel = "INFO"

    # How clock times are written everywhere (admin agenda, booking pages, messages):
    # ``24h`` (default), ``12h`` or ``locale`` (per language). Dates always follow the locale.
    time_format: ClockStyle = ClockStyle.H24
    # ADR 0060 §6 (class D): "Appointments via OpenPlanner" with the product mark at the foot of
    # the booking pages and in the HTML part of the participant's emails.
    product_footer: bool = True

    # Worker loop: poll interval and the heartbeat file its container healthcheck reads.
    worker_poll_seconds: float = 30.0
    worker_heartbeat_path: Path = Path("data/worker.heartbeat")
    worker_heartbeat_max_age_seconds: float = 120.0
    # ADR 0031: system events (job outcomes) in the audit log are deleted after this many
    # days; admin actions are kept.
    system_event_retention_days: int = Field(default=90, ge=1, le=3650)
    # ADR 0068 (class C): request events (every call to Webex and WxCC for a booking) are
    # many and only useful while a failure is fresh, so they go earlier than the rest.
    integration_request_retention_days: int = Field(default=30, ge=1, le=365)
    # ADR 0084 step 3 (class C): an archived group is erased by the worker this many days
    # after it was archived, once no booking, closure or API client refers to it.
    group_erase_after_days: int = Field(default=30, ge=1, le=365)
    # ADR 0068 (class C): a pending job this many minutes past its planned time counts as
    # overdue in a group's "Koppeling controleren".
    job_overdue_minutes: int = Field(default=10, ge=1, le=1440)
    # ADR 0036 point 4 (class C): the p95 write time above which System status warns, and how long
    # the hourly write-lock measurements are kept.
    load_p95_warn_ms: int = Field(default=1000, ge=100, le=10000)
    load_retention_days: int = Field(default=30, ge=7, le=365)
    # ADR 0040: grades of the data volume. Below these free-space percentages (or above
    # DATABASE_MAX_MB, default no limit) the worker records a system event, logs a warning or
    # error every hour and /readyz answers "degraded".
    storage_low_free_percent: float = Field(default=15.0, gt=0, lt=100)
    storage_critical_free_percent: float = Field(default=5.0, gt=0, lt=100)
    database_max_mb: int | None = Field(default=None, ge=1)
    # ADR 0040 / 0034 (class B, deployment): name of this installation in every log line and
    # event record, so a log platform that receives several can tell them apart. Empty: none.
    installation_name: str = Field(default="", pattern=r"^[A-Za-z0-9_.-]{0,64}$")
    # ADR 0034, AU-4 and ADR 0053 (class C, platform; env until the settings registry of ADR
    # 0042): security events (rejected webhooks, failing token refreshes, attempts on public
    # entry points) are written at most once per kind and caller per this many minutes; the
    # rest are counted into the next one.
    security_event_window_minutes: int = Field(default=15, ge=1, le=1440)
    # ADR 0053 (class C, platform; env until the settings registry of ADR 0042): how many
    # windows (kind of event × caller) a process keeps; beyond that, callers count as "many".
    security_event_max_sources: int = Field(default=1000, ge=10, le=100_000)
    # ADR 0040, part 3 (class C, platform; env until the settings registry of ADR 0042): one
    # CSV export of the audit log holds at most this many rows and covers at most this many
    # days; a larger one is refused, never cut short.
    audit_export_max_rows: int = Field(default=100_000, ge=1_000, le=1_000_000)
    audit_export_max_days: int = Field(default=366, ge=1, le=3660)
    # ADR 0092 (class C, platform): the largest unpacked size (WOFF2 totalSfntSize) of an
    # uploaded font; a family with many glyphs may need more. A fixed rule: at most 64 tables.
    max_font_unpacked_bytes: int = Field(default=2_000_000, ge=256_000, le=8_000_000)
    # ADR 0136 step 2 (class C, platform): the largest instruction video an organisation may
    # upload for the test call, in bytes; it is stored in the database and in every backup.
    max_instruction_video_bytes: int = Field(default=20_000_000, ge=1_000_000, le=100_000_000)
    # ADR 0089, ADR 0099 (class C, platform): the largest configuration document the portal and the
    # API accept, in MB; fonts and closure images make up most of a document. The name stays.
    configuration_package_max_mb: int = Field(default=64, ge=1, le=512)
    # ADR 0004 §7 (class C, platform): the largest ``.po`` file the portal accepts as the texts of
    # one language, in MB; the shipped Dutch catalogue is about 0.5 MB with its source comments.
    text_import_max_mb: int = Field(default=4, ge=1, le=16)
    # ADR 0004 §7 (class C, platform): how many languages the superuser may add to the shipped
    # ``nl`` and ``en``; each one is read into memory with its texts at every refresh.
    languages_max: int = Field(default=10, ge=1, le=30)
    # ADR 0099 (class C, platform): an apply whose plan holds more changes is refused, a guard
    # against a mistaken `replace` document.
    configuration_apply_max_changes: int = Field(default=500, ge=1, le=10_000)
    # ADR 0099 (class C, platform): how long the portal keeps an uploaded document after its plan
    # is shown, so the apply button works on exactly the reviewed document, in minutes.
    configuration_review_minutes: int = Field(default=30, ge=5, le=240)
    # ADR 0099 point 8a (class B): the host's recorded exception that lets a superuser export
    # the configuration with its secrets in clear text. Off by default; never a portal setting,
    # because it switches a protection off.
    configuration_plaintext_export_allowed: bool = False
    # ADR 0040, part 4 (class C, platform; env until the settings registry of ADR 0042): how
    # long each category of audit event is kept. Admin actions 2 years (product owner,
    # 2026-10-29), security 1 year, debug events 7 days; system events above. Diagnostic mode
    # ends by itself after DIAGNOSTIC_MODE_HOURS.
    audit_retention_days: int = Field(default=730, ge=365, le=3650)
    # ADR 0102 point 12 (class C, platform): days after pii_purged_at until a booking row is
    # merged into a daily count per group and deleted.
    booking_row_retention_days: int = Field(default=730, ge=365, le=3650)
    # ADR 0117 (class C, platform): whether state changes are written as usage facts for the
    # reports. A feature switch, not a protection: off writes nothing and hides the screens.
    reporting_enabled: bool = True
    # ADR 0117 (class C, platform): how long a usage fact stays as the outbox and rebuild source,
    # how long the hourly rollup lives, and how often the worker rolls facts up.
    reporting_event_retention_days: int = Field(default=35, ge=7, le=90)
    reporting_retention_months: int = Field(default=25, ge=13, le=60)
    reporting_rollup_interval_minutes: int = Field(default=15, ge=5, le=240)
    # ADR 0117 point 8: the smallest count a report shows (class C, platform, floor 3), and what
    # an organisation may raise it to for its own view (class D, never lower).
    reporting_min_cell_size: int = Field(default=5, ge=3, le=20)
    reporting_org_min_cell_size: int = Field(default=3, ge=3, le=50)
    # ADR 0117 point 9 (class D, organisation): whether the team's load is written and shown per
    # team member. Off by default: no team fact is written while it is off.
    reporting_staff_view_enabled: bool = False
    # ADR 0117 point 20: the wallboard. How often it asks for fresh figures (class C, platform),
    # and the wait after which it says *long wait* (class D, organisation).
    reporting_wallboard_refresh_seconds: int = Field(default=10, ge=5, le=120)
    reporting_wallboard_wait_alert_minutes: int = Field(default=5, ge=1, le=60)
    # ADR 0117 point 20: display links for a screen nobody signs in at. Whether they may be made,
    # the default networks, whether *pin to the first address* is ticked, all the organisation's
    # (class D); the longest life of a link is the platform's (class C).
    reporting_wallboard_display_links_enabled: bool = False
    reporting_wallboard_link_networks: str = Field(default="", max_length=1500)
    reporting_wallboard_link_pin_default: bool = False
    reporting_wallboard_link_max_days: int = Field(default=30, ge=1, le=90)
    # ADR 0117 point 15 (class C, platform): also write every non-team usage fact as the log line
    # usage.fact for the log destinations; no personal data. Off by default.
    reporting_usage_events_to_log: bool = False
    # ADR 0117 point 12 (class C, platform): most rows and most days one report CSV may hold; more
    # is refused with a code, never cut short.
    reporting_export_max_rows: int = Field(default=100_000, ge=1_000, le=1_000_000)
    reporting_export_max_days: int = Field(default=400, ge=31, le=1100)
    # ADR 0117 point 13 (class C, platform): cells per API page, and calls per minute per client.
    reporting_api_page_size: int = Field(default=1000, ge=100, le=10_000)
    reporting_api_rate_per_minute: int = Field(default=30, ge=5, le=300)
    # ADR 0117 point 16: the digest mail. Send hour and whether the mail holds figures are the
    # organisation's (class D); how late a missed digest is still sent and how many subscriptions an
    # organisation may have are the platform's (class C).
    reporting_digest_send_hour: int = Field(default=7, ge=0, le=23)
    reporting_digest_include_numbers: bool = True
    reporting_digest_late_hours: int = Field(default=24, ge=1, le=72)
    reporting_digest_max_subscriptions: int = Field(default=20, ge=1, le=200)
    security_event_retention_days: int = Field(default=365, ge=30, le=3650)
    diagnostic_event_retention_days: int = Field(default=7, ge=1, le=90)
    diagnostic_mode_hours: int = Field(default=24, ge=1, le=72)
    # ADR 0085 (class C): TRACE set in the portal falls back sooner than the other levels, and
    # a statement slower than this many milliseconds leaves a ``sql.slow`` trace line.
    trace_level_max_hours: int = Field(default=4, ge=1, le=24)
    sql_slow_ms: int = Field(default=200, ge=10, le=10_000)
    # ADR 0085 point 4 (class C): how the senders of the log destinations batch, wait and back
    # off. Every process keeps one bounded queue per destination.
    log_ship_batch_size: int = Field(default=100, ge=1, le=1000)
    log_ship_flush_seconds: int = Field(default=2, ge=1, le=60)
    log_ship_timeout_seconds: int = Field(default=5, ge=1, le=30)
    log_ship_queue_size: int = Field(default=10_000, ge=1_000, le=100_000)
    log_ship_backoff_max_seconds: int = Field(default=300, ge=10, le=3600)

    # ADR 0044: how many days ahead the shortfall summary (group page, dashboard) looks.
    # Class D organisation (ADR 0042, settings registry).
    shortfall_horizon_days: int = Field(default=14, ge=1, le=60)
    # ADR 0122: wrap-up minutes added to every appointment of a shared capacity pool, read at
    # admission and fixed into the commitment's end. Class D organisation (settings registry);
    # first read by the booking path of ADR 0122 step 5.
    treatment_buffer_minutes: int = Field(default=0, ge=0, le=120)
    # ADR 0121 step 5: how long a claimed request may wait for its start before it goes back to
    # the queue, fixed into the work item at the claim. Class D organisation.
    assignment_start_lease_minutes: int = Field(default=5, ge=1, le=30)
    # ADR 0123 point 7 and the *Settings* table: what the participant is called to staff (the
    # first name, or the organisation's word) and what staff are called to the participant (the
    # screen name kept with their record, their account name, or the organisation's word).
    # Class D organisation.
    embedded_call_display_name: Literal["first_name", "term"] = "first_name"
    embedded_call_staff_name: Literal["screen_name", "name", "term"] = "screen_name"
    # ADR 0123 point 11 and the *Settings* table: whether the participant of an embedded call is
    # ever shown a way into the video platform's own app. Class D organisation. Since step 6a a
    # service may set its own (``groups.embedded_call_webex_option``); this value is the default
    # of every service that has not (empty there means "as the organisation").
    embedded_call_webex_option: Literal["hidden", "on_failure", "always"] = "hidden"
    # ADR 0123 point 5 and step 6b: the address of the organisation's privacy statement, linked
    # from the call page. An https address of at most 2,048 characters (``app.domain.
    # privacy_statement``); empty means no link. Class D organisation.
    privacy_statement_url: str | None = None
    # ADR 0121 step 5: the watchdog: hours after the appointment's end before unstarted work
    # expires and started work is marked for recovery. Class D organisation.
    request_unresolved_hours: int = Field(default=24, ge=1, le=168)
    # ADR 0121 step 7: an immediate request is taken in only when a start fits within this many
    # minutes (ADR 0122 section 4). Class D organisation.
    on_demand_admission_lookahead_minutes: int = Field(default=120, ge=15, le=480)
    # ADR 0044: changes by one planner per hour above which a system event warns (never
    # blocks). Class C platform (ADR 0042, settings registry).
    planner_changes_alert_per_hour: int = Field(default=50, ge=5, le=1000)
    # ADR 0044 §2: requests for participants' contact details by one person per hour above
    # which a system event warns (never blocks). Class C platform.
    contact_reveals_alert_per_hour: int = Field(default=20, ge=5, le=500)
    # ADR 0158: requests one real login allows, over how many hours; above it every session of
    # the person ends and a new login at the provider follows. Class C platform.
    contact_reveals_login_limit: int = Field(default=50, ge=10, le=1000)
    contact_reveals_login_hours: int = Field(default=24, ge=1, le=168)
    # ADR 0072 (announced in ADR 0043): how often the own queue, a claimed booking and the
    # participant's waiting page ask the server for a change. Class C platform.
    queue_refresh_seconds: int = Field(default=10, ge=5, le=60)
    # ADR 0061 §4 (OV-5): whether the overview's widgets refresh themselves, and how often.
    # Class C platform.
    overview_live_enabled: bool = True
    overview_poll_seconds: int = Field(default=10, ge=5, le=60)
    # ADR 0096: the most widgets a personal overview layout may hold. Class C platform.
    overview_max_widgets: int = Field(default=12, ge=4, le=24)
    # ADR 0076 step 2: how long after the trial link was followed the booking page flags that
    # nobody entered the meeting. Class D organisation.
    trial_entry_wait_minutes: int = Field(default=3, ge=1, le=30)
    # ADR 0061 OV-7: the longest wait in an own queue above which a warning alert is raised,
    # and the target the queue widget compares against. Class D organisation.
    queue_wait_warning_minutes: int = Field(default=8, ge=1, le=120)
    queue_wait_target_minutes: int = Field(default=5, ge=1, le=120)
    # ADR 0160: when the new bookings of 24 hours are a wave: above this many, and above this
    # many times the usual number of a day. Class D organisation.
    booking_wave_minimum: int = Field(default=20, ge=5, le=200)
    booking_wave_factor: int = Field(default=3, ge=2, le=10)
    # ADR 0010: how old a meeting status may be before the agenda asks the video provider, and
    # how often the agenda's live region asks the server. Class C platform.
    meeting_status_refresh_seconds: int = Field(default=30, ge=10, le=300)
    # ADR 0044: a planner's request to choose a new time lapses this many days after the
    # original start, with one reminder this many days before. Class D organisation (ADR 0042,
    # settings registry).
    planner_rebook_days: int = Field(default=14, ge=1, le=30)
    planner_rebook_reminder_days: int = Field(default=3, ge=1, le=29)
    # ADR 0057: a proposed new time is held this many hours (never beyond the proposed slot's
    # change deadline), with one reminder this many hours before its deadline (0 = none); the
    # assistant looks this many days around the original day and this many minutes around its
    # time of day. Class D organisation (ADR 0042, settings registry).
    reschedule_proposal_confirm_hours: int = Field(default=48, ge=4, le=168)
    reschedule_proposal_reminder_hours: int = Field(default=12, ge=0, le=72)
    reschedule_search_days: int = Field(default=14, ge=1, le=60)
    reschedule_time_tolerance_minutes: int = Field(default=60, ge=0, le=240)
    # ADR 0149: how long personal data is kept after the appointment, the cancellation or the
    # lapse, in hours. Class D organisation; it only shortens the fixed 24 hours and has no off
    # value.
    personal_data_retention_hours: int = Field(default=24, ge=1, le=24)
    # ADR 0102: the most personal data of a booking on hold is kept after the end of its original
    # slot, also while the closure has no end, and how many days before it the administrators
    # are told. Class D organisation (ADR 0042, settings registry); the maximum has no off value.
    closure_max_retention_days: int = Field(default=90, ge=30, le=180)
    closure_max_notice_days: int = Field(default=14, ge=3, le=28)
    # ADR 0055: custom fields per group's booking form at most (class C platform), and the
    # country of phone numbers typed without a country code (class D organisation).
    booking_form_max_custom_fields: int = Field(default=5, ge=0, le=15)
    # ADR 0081: subjects a group may give participants to choose from (class C platform).
    max_subjects_per_group: int = Field(default=20, ge=1, le=100)
    # ADR 0121: skills (not archived) an organisation's catalogue and counted capacity pools it
    # may keep at most (class C platform).
    max_skills_per_organisation: int = Field(default=100, ge=10, le=500)
    max_capacity_pools_per_organisation: int = Field(default=50, ge=5, le=200)
    # ADR 0121: flows (not archived) a service may keep at most (class C platform).
    max_flows_per_service: int = Field(default=20, ge=3, le=100)
    phone_default_region: str = Field(default="NL", pattern=r"^[A-Z]{2}$")
    # ADR 0056: a participant confirms a booking by email link within the earlier of this many
    # hours after booking and this many hours before the start, with this many reminders.
    # Class D organisation (ADR 0042, settings registry).
    booking_confirm_window_hours: int = Field(default=24, ge=1, le=72)
    booking_confirm_cutoff_hours: int = Field(default=2, ge=0, le=24)
    booking_confirm_reminders: int = Field(default=1, ge=0, le=3)
    # ADR 0056: less time to confirm than this switches to the short-notice rule, and no
    # reminder goes closer to the deadline. Class C platform (ADR 0042, settings registry).
    booking_confirm_min_minutes: int = Field(default=15, ge=5, le=120)

    # Links in messages (manage link, calendar UID) are built from this base URL.
    public_base_url: str = "http://127.0.0.1:8000"
    # Where Webex and WxCC deliver webhooks, if not PUBLIC_BASE_URL: an https tunnel or staging
    # host, while the OIDC redirect and the links stay on PUBLIC_BASE_URL (runbook, Webhooks).
    webhook_base_url: str | None = None

    # ADR 0011. Required in production; in development a shared key is generated in the data
    # volume (see app.keys).
    management_token_key: SecretStr | None = None
    # ADR 0094: the key before a rotation. Links of bookings made under it keep working while it
    # is set; empty outside a rotation. Class A: env or MANAGEMENT_TOKEN_KEY_PREVIOUS_FILE only.
    management_token_key_previous: SecretStr | None = None
    dev_token_key_path: Path = Path("data/dev-token.key")

    # Outgoing mail: the fallback for organisations without their own SMTP server in the admin
    # portal (ADR 0022). Without SMTP_HOST the worker sends no such mail (jobs stay pending).
    # SMTP_TLS (or port 465) means implicit TLS; SMTP_STARTTLS upgrades a plain connection.
    # A login needs one of the two. SMTP_USER / SMTP_USER_PASSWORD are accepted as aliases.
    smtp_host: str | None = None
    smtp_port: int = 25
    smtp_starttls: bool = False
    smtp_tls: bool = False
    smtp_username: str | None = Field(
        default=None, validation_alias=AliasChoices("smtp_username", "smtp_user")
    )
    smtp_password: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("smtp_password", "smtp_user_password")
    )
    # Class B (ADR 0091): the host's recorded exception for a relay without TLS. In production
    # mail without STARTTLS or TLS is refused unless this is true; never a portal setting.
    smtp_plaintext_relay_allowed: bool = False
    mail_from: str = "OpenPlanner <noreply@openplanner.invalid>"
    # ADR 0073 step 2: how often the worker re-checks SPF, DKIM and DMARC of each sender domain.
    mail_domain_recheck_hours: int = Field(default=24, ge=1, le=168)

    # Admin portal (ADR 0013). Without OIDC_DISCOVERY_URL the admin portal is disabled.
    session_secret: SecretStr | None = None
    dev_session_key_path: Path = Path("data/dev-session.key")
    admin_session_hours: int = 8
    # A change needs a login of at most this age; older sessions are sent to the IdP first,
    # which refreshes the roles (invisible with an active SSO session).
    admin_reauth_minutes: int = 60
    # ADR 0098: the server-side session ends after this many idle minutes, and a person holds at
    # most this many sessions at once (the one idle longest lapses). Class C, platform.
    admin_idle_minutes: int = Field(default=60, ge=15, le=120)
    admin_max_sessions_per_person: int = Field(default=5, ge=1, le=20)
    # ADR 0162 step 4: who approves a heavy change, how long one administrator waits, and how
    # long a change stays open. Class C; the portal never ends the approval.
    heavy_change_approval: Literal["none", "two_people", "one_administrator"] = "none"
    heavy_change_wait_hours: int = Field(default=24, ge=4, le=168)
    heavy_change_open_days: int = Field(default=7, ge=1, le=30)
    # ADR 0093: how long a participant's browser keeps the right to use a booking after it last
    # did. At least 20 hours, so no form has a time limit in practice (WCAG 2.2.1). Class C.
    participant_link_session_hours: int = Field(default=24, ge=20, le=168)
    # ADR 0123: the participant's call in our own page. The switch stays off until the
    # conditions of its point 18 are met; the connect values are how long and how often the page
    # tries before it says it cannot connect. Class C, platform.
    embedded_call_enabled: bool = False
    # Class B (ADR 0123 point 18): the host's record that the conditions of point 18 are met (the
    # supplier's answers, the DPIA, the accessibility pass, the guest's messaging risk). In
    # production the switch above stays off without it, from the environment or the portal.
    embedded_call_production_allowed: bool = False
    embedded_call_connect_seconds: int = Field(default=30, ge=10, le=90)
    embedded_call_connect_attempts: int = Field(default=3, ge=1, le=5)
    # ADR 0123 point 6: guest tokens one booking may ask for in an hour (step 4a). Class C.
    embedded_call_token_per_booking_per_hour: int = Field(default=10, ge=5, le=30)
    # ADR 0123 step 5c: how often the call page asks who is in the call (and, from step 7c, for the
    # chat's new messages), in seconds. One poll for the page. Class C.
    embedded_call_chat_poll_seconds: int = Field(default=3, ge=2, le=10)
    # ADR 0123 step 7b: how many chat messages one participant may send in a minute (class C,
    # platform) and the longest one (class D, organisation).
    embedded_call_chat_per_minute: int = Field(default=20, ge=5, le=60)
    embedded_call_chat_max_chars: int = Field(default=1000, ge=200, le=4000)
    # ADR 0136: how long the echo test of the test call records the microphone, in seconds
    # (class D, organisation).
    test_call_echo_seconds: int = Field(default=5, ge=3, le=10)
    # ADR 0164: the account and the site that hold the trial calls, apart from the appointments
    # (class D, organisation). Empty: the group's own host.
    trial_call_host_email: str | None = None
    trial_call_site: str | None = None
    # Minutes after an appointment's end that its join page, call page and guest token still
    # open the call (class D, organisation; a direct call keeps ``JOIN_CLOSES_AFTER``).
    join_closes_after_minutes: int = Field(default=5, ge=0, le=JOIN_CLOSES_AFTER_MINUTES)
    # ADR 0123 step 5e: how many minutes after the appointment's start the call page's waiting
    # room says that it takes longer than usual and shows the organisation's contact details
    # (class D, organisation).
    embedded_call_lobby_late_minutes: int = Field(default=5, ge=1, le=30)
    # ADR 0046, staff directory. An admin's "last seen" is written at most once per this many
    # seconds (class C, platform; ADR 0042 registry).
    staff_last_seen_interval_seconds: int = Field(default=300, ge=60, le=3600)
    # ADR 0046 point 9: a person's name, roles and memberships are erased after this many days
    # without a login (class C, platform). The subject stays, so the audit log still resolves.
    staff_retention_days: int = Field(default=365, ge=90, le=1825)
    # Without a login for this many days, a person is marked dormant in the staff list
    # (class D, organisation; one value for every organisation until the portal stores it).
    staff_dormant_after_days: int = Field(default=90, ge=14, le=365)
    # ADR 0046 point 9b: suspend a person who has not logged in for this many days, before the
    # retention erases the record (class D, organisation). On unless an organisation switches
    # it off.
    staff_auto_suspend_enabled: bool = True
    staff_auto_suspend_after_days: int = Field(default=180, ge=30, le=730)
    admin_timezone: str = "Europe/Amsterdam"
    oidc_discovery_url: str | None = None
    # The issuer the discovery document and every ID token must carry, compared exactly. Empty:
    # the discovery URL without its /.well-known/openid-configuration suffix. Needed when the
    # web container reaches the IdP on another address than the one the IdP announces.
    oidc_issuer: str | None = None
    oidc_client_id: str = "openplanner-admin"
    oidc_client_secret: SecretStr | None = None
    oidc_scopes: str = "openid profile email"
    # ADR 0095: the bundled Keycloak's admin API, for managing staff in the portal. Class A:
    # needed before the portal can ask the provider anything. Empty URL: no directory.
    keycloak_admin_url: str | None = None
    keycloak_directory_client_id: str = "openplanner-directory"
    keycloak_directory_client_secret: SecretStr | None = None
    # ADR 0095: validity of the invitation and reset link, and the switch of the actions.
    staff_invite_expiry_days: int = Field(default=7, ge=1, le=30)
    staff_directory_enabled: bool = True
    # ADR 0106: staff of the bundled Keycloak log in as <name>@<organisation>.<this suffix>.
    bundled_idp_login_suffix: str = DEFAULT_SUFFIX
    # ADR 0100: the admin must show a second factor (amr/acr in the ID token). Class B. Off by
    # default: the bundled Keycloak sets it on; another provider turns it on once the IdP team
    # has named its amr/acr values. The IdP owns the MFA itself.
    admin_mfa_required: bool = False
    # ADR 0162 step 3: a heavy change (superusers, identity providers, log destinations, alert
    # targets, the configuration document) asks the person to really log in first. Class B: the
    # way out for a provider that sends no ``auth_time``; never a portal setting.
    admin_proven_login_required: bool = True
    # ``acr_values`` asked for at login (space separated).
    oidc_acr_values: str = "mfa"
    # Values that count as proof (space separated). amr: RFC 8176. acr: empty means the values
    # asked for above.
    oidc_mfa_amr_values: str = "hwk mfa otp swk"
    oidc_mfa_acr_values: str = ""
    oidc_role_claim: str = "roles"
    oidc_organisation_claim: str = "organisations"
    oidc_group_claim: str = "groups"
    oidc_role_superuser: str = "openplanner-superuser"
    oidc_role_org_admin: str = "openplanner-org-admin"
    oidc_role_group_admin: str = "openplanner-group-admin"
    oidc_role_auditor: str = "openplanner-auditor"
    oidc_role_agent: str = "openplanner-agent"
    # ADR 0049: one claim with role and scope per value. The mode is class B: moving back to
    # ``legacy`` weakens a protection, which the portal may never do. ``entitlements`` is the
    # default since step 4d (E4); ``legacy`` stays one release as the rollback.
    oidc_claim_mode: Literal["legacy", "shadow", "entitlements"] = "entitlements"
    oidc_entitlement_claim: str = "openplanner_entitlements"
    oidc_entitlement_prefix: str = "openplanner"
    oidc_entitlements_max_values: int = Field(default=200, ge=20, le=1000)
    # ADR 0049 point 17: how far back the mapping page lists refused values.
    idp_mapping_refused_window_days: int = Field(default=30, ge=7, le=365)
    # ADR 0083: organisation identity providers per organisation (two: a migration from one
    # IdP to the next without a gap).
    idp_max_per_organisation: int = Field(default=2, ge=1, le=5)
    # ADR 0083 point 12: a verified domain whose TXT record went missing keeps routing this long.
    idp_domain_grace_days: int = Field(default=7, ge=0, le=30)
    # ADR 0083 point 12: how often the worker re-checks the TXT record of a routing domain.
    idp_domain_recheck_hours: int = Field(default=24, ge=1, le=168)

    # Integration secrets at rest (ADR 0008): AES-256-GCM under a key derived from this value.
    settings_encryption_key: SecretStr | None = None
    # ADR 0094: the key before a rotation; sealed values under it stay readable until
    # ``python -m app.cli rekey`` has sealed them again. Empty outside a rotation.
    settings_encryption_key_previous: SecretStr | None = None
    dev_settings_key_path: Path = Path("data/dev-settings.key")

    # Webex Service App (ADR 0017/0018): one app for meetings and WxCC work items. The refresh
    # token bootstraps the token store; later tokens are rotated and stored encrypted.
    webex_client_id: str | None = None
    webex_client_secret: SecretStr | None = None
    webex_refresh_token: SecretStr | None = None
    webex_api_base_url: str = "https://webexapis.com/v1"
    webex_webhook_secret: SecretStr | None = None
    # ADR 0124 point 8: the webhook secret before a rotation of the installation's own secret,
    # set only during one. It verifies for ``webhook_secret_overlap_minutes`` counted from the
    # moment the application first saw the current secret; remove it afterwards (System status
    # says when). Class C like its sibling and declared exactly like it: not editable in the
    # portal (``GENERATED_SECRETS``) and no ``X_FILE``, which is for the bootstrap secrets of
    # classes A and B (ADR 0042 section 9): one rule for the four webhook secrets.
    webex_webhook_secret_previous: SecretStr | None = None
    # WxCC API host of the organisation's region, e.g. https://api.wxcc-eu1.cisco.com.
    wxcc_api_base_url: str | None = None
    wxcc_webhook_secret: SecretStr | None = None
    wxcc_webhook_secret_previous: SecretStr | None = None

    # Rate limits on public endpoints (CLAUDE.md security baseline).
    rate_limit_enabled: bool = True
    # ADR 0036: where the counters live. Memory (this process) unless several web processes must
    # count together; then a shared store of the limits library. Class B: tied to the host. A
    # secret, as its address may carry credentials (also as RATE_LIMIT_STORAGE_URI_FILE).
    rate_limit_storage_uri: SecretStr | None = None

    # ADR 0132 step 2 (class B): whether *Apply* may create objects in an organisation's contact
    # center at all; off, the portal only plans. The objects' values are the organisation's
    # (class D): a queue's service level and longest wait, an agent's capacity per task kind.
    contact_center_provisioning_write: bool = False
    contact_center_queue_service_level_seconds: int = Field(default=60, ge=1, le=3600)
    contact_center_queue_max_wait_seconds: int = Field(default=3600, ge=60, le=86400)
    contact_center_agent_capacity_form: int = Field(default=1, ge=1, le=5)
    contact_center_agent_capacity_conversation: int = Field(default=1, ge=1, le=5)

    # ADR 0085 point 7 (class B, kill switch): off stops every log destination without deleting
    # its configuration, for an incident in which the platform's own traffic is the problem.
    log_shipping_enabled: bool = True

    # Simulator for platform events on admin booking pages; off unless switched on, refused in
    # production (docs/runbook.md, section 10).
    simulator_enabled: bool = False
    # ADR 0138 point 3 (class B): one data controller (single, today's installation) or several
    # sharing it (shared, the SaaS variant). It moves the trust boundary of the installation, so
    # it is the host's; production refuses shared while a condition of ADR 0138 is open.
    tenancy_mode: TenancyMode = TenancyMode.SINGLE
    # ADR 0138 point 21 (class B): the ISO 3166-1 alpha-2 code of the country the installation
    # runs in; shared mode needs a member state of the European Union. Tied to the host.
    hosting_country: str | None = None
    # ADR 0137 point 2 (class B): opens the public sign-up of evaluation organisations on a demo
    # installation; off unless switched on, refused in production.
    evaluation_signup_enabled: bool = False
    rate_limit_bookings: str = "10/hour"
    rate_limit_reads: str = "60/minute"
    # Links that match no booking, per IP address and path-independent (ADR 0011, 0042 §7).
    rate_limit_unknown_links: str = "20/hour"
    # Inbound webhooks (ADR 0124 point 5, class C): calls a minute per platform, organisation and
    # source address. The off switch stays RATE_LIMIT_ENABLED.
    rate_limit_webhook_per_minute: int = Field(default=600, ge=60, le=6000)
    # Inbound webhooks (ADR 0124 point 3): where the calls may come from. The installation's
    # defaults per platform are class C (networks, comma or line separated, at most 32; empty:
    # any source); a connection's own list replaces them. Whether an address without any list
    # accepts is the host's (class B): a protection is not switched off from the portal.
    webhook_source_networks_video: str = Field(default="", max_length=1600)
    webhook_source_networks_contact_center: str = Field(default="", max_length=1600)
    webhook_source_networks_required: bool = False
    # Inbound webhooks (ADR 0124 point 10): how many refusals of the kinds a passer-by cannot
    # cause alone (a stale delivery, a refusal from inside a connection's own list, a refusal for
    # the network after a delivery, unknown work) one address may have inside the event window
    # before one system event says so. Class C platform.
    webhook_refusal_alert_count: int = Field(default=20, ge=5, le=1000)
    # ADR 0124 point 8: how long the previous webhook secret keeps verifying after a rotation, for
    # an organisation's secret and for the installation's own; 0 is at once. Class C platform.
    webhook_secret_overlap_minutes: int = Field(default=60, ge=0, le=1440)

    # ADR 0035: how many host websites one organisation may allow for the widget. Class C.
    embedding_max_origins: int = Field(default=20, ge=1, le=100)

    # Machine API for contact-center bots (ADR 0023). Off: the routes do not exist. On: the
    # superuser still switches it on in the admin portal and registers each client there.
    agent_api_enabled: bool = False
    # ADR 0159: the operations client of who runs the installation, registered at start-up. The
    # secret is class A (also as OPERATIONS_CLIENT_SECRET_FILE), its networks class B.
    operations_client_secret: SecretStr | None = None
    operations_client_networks: str = ""
    rate_limit_agent_tokens: str = "10/minute"
    rate_limit_agent_calls: str = "120/minute"
    # ADR 0023 step 2: change requests by a bot, named by phone number and appointment code.
    # Switch and confirm time class D (organisation); the per-client limit class C.
    agent_change_requests_enabled: bool = False
    agent_change_request_minutes: int = Field(default=60, ge=10, le=1440)
    agent_change_requests_per_hour: int = Field(default=20, ge=1, le=120)
    # ADR 0023 step 2b: a quiet period per booking (D) and how long requests are kept (C).
    agent_change_request_cooldown_minutes: int = Field(default=10, ge=1, le=1440)
    agent_change_request_retention_days: int = Field(default=30, ge=1, le=365)

    # Updates from the admin portal (ADR 0029). APP_VERSION is baked into release images by
    # main.yml; UPDATE_REPOSITORY (owner/name) switches the hourly release check on. The token
    # is only needed for a private repository and needs read access to its contents only.
    # APP_COMMIT (class B, build: baked into every image by main.yml, ADR 0052) is the git
    # commit the image was built from; empty for a local build.
    app_version: str = ""
    app_commit: str = Field(default="", pattern=r"^([0-9a-f]{7,40})?$")
    # Class B (WP-C2): the registry digest the host pinned this image at (``sha256:`` and 64
    # hex digits). An image cannot know its own digest, so the host sets it when it pins one;
    # ``evidence`` reports it when known and says "unknown" otherwise.
    app_image_digest: str = Field(default="", pattern=r"^(sha256:[0-9a-f]{64})?$")
    update_repository: str | None = None
    update_check_token: SecretStr | None = None
    # ADR 0116 point 11 (class B, tied to the host's network): where a host without GitHub reads
    # the release index of the bundle it was given: an https address or a file on the worker's
    # volume (``file:///app/data/release-index.json``). Empty: the releases of UPDATE_REPOSITORY.
    update_index_url: str | None = None
    # ADR 0059, 0065: UPDATE_CHANNEL (class C) says whether release candidates are offered too;
    # UPDATE_AUTO_APPLY (C) lets the worker request an update itself. The superuser sets both
    # in the portal; here they are the code defaults and, when set, the environment lock.
    # Neither is allowed in production, from the environment or from the portal.
    update_channel: Literal["release", "rc"] = "release"
    update_auto_apply: bool = False
    # ADR 0116 point 9 (class C): UPDATE_LINE ``X.Y`` follows the patches of one minor only;
    # UPDATE_WINDOW (``mon 02:00-04:00, sat 01:00-05:00`` in ``admin_timezone``) bounds when
    # the worker requests and the updater claims an automatic update. Auto-apply works in
    # production only with a window set.
    update_line: str = ""
    update_window: str = ""
    # ADR 0144 (class C): where the release notes for readers are. The updates page links
    # every offered version to its heading there. Empty: no link, the release on GitHub only.
    release_notes_url: str | None = "https://openplanner.nl/release-notes/"
    # ADR 0116 point 6 (class B, build: baked into the image next to APP_VERSION): a database
    # last run by an older version must upgrade through this stop first. It applies only to
    # images at or above it, so images before 1.0.0 know no stop.
    min_upgrade_from: str = "1.0.0"
    # Class C: minutes between two release checks by the worker; "Check now" on the updates
    # page asks for one ahead of time. GitHub allows 60 anonymous calls per hour per address,
    # so the portal floor is 5 minutes.
    update_check_minutes: int = Field(default=60, ge=1, le=1440)
    # Class C: minutes a request the host updater claimed may stay silent (no step reported)
    # before the application ends it as failed (`updater_stalled`). A dead updater (disk full,
    # host restart) otherwise blocks every later request for ever. An update takes minutes;
    # the updater's own health wait is 5 minutes.
    update_stalled_minutes: int = Field(default=120, ge=15, le=1440)
    # Long data migrations (ADR 0116 point 8, class C): rows per batch under the write lock, and
    # how long a failed step waits before the worker tries it again.
    data_migration_batch_rows: int = Field(default=500, ge=50, le=10000)
    data_migration_retry_minutes: int = Field(default=15, ge=1, le=1440)

    # Maintenance mode (ADR 0038). MAINTENANCE_MODE (class B, deployment: needed while the
    # database is unavailable or being restored) switches it on from the environment; the
    # portal shows that and cannot switch it off.
    maintenance_mode: bool = False
    # Class C (platform, ADR 0042): how long the web process trusts its last read of the
    # maintenance switch; ADR 0038 sets 5 seconds as the upper bound.
    maintenance_cache_seconds: float = Field(default=5.0, ge=0, le=5)
    # Class C: the Retry-After of participant pages and machine-API writes refused during
    # maintenance (seconds); maintenance has no automatic end, so this is a polite guess.
    maintenance_retry_after_seconds: int = Field(default=300, ge=30, le=3600)
    # Class C: maintenance on longer than this many hours is reported as a system event by the
    # worker (ADR 0038 §6), and again every MAINTENANCE_ALERT_REPEAT_HOURS while it lasts.
    maintenance_alert_hours: int = Field(default=4, ge=1, le=72)
    maintenance_alert_repeat_hours: int = Field(default=24, ge=1, le=168)
    # Class C: the certificate of the public address (ADR 0064): how often the worker probes
    # it, below how many days left it warns, and how often a lasting finding is repeated.
    tls_check_interval_hours: int = Field(default=6, ge=1, le=168)
    tls_expiry_warning_days: int = Field(default=20, ge=1, le=60)
    tls_alert_repeat_hours: int = Field(default=24, ge=1, le=168)
    # Class B (ADR 0091 point 3): uvicorn serves HTTPS to an own reverse proxy on another machine
    # when both files are set (docker-compose.yml passes them on); both or neither. The
    # forwarded addresses are read by uvicorn itself and only inspected here, for System status.
    web_tls_cert_file: Path | None = None
    web_tls_key_file: Path | None = None
    forwarded_allow_ips: str | None = None
    # Class B (ADR 0086): the worker's round trip to the public address; off only for a network
    # that cannot reach its own public name from inside (NAT without hairpin).
    public_address_check_enabled: bool = True
    # ADR 0112: the public root of the proxy's internal certificate authority. The certificate
    # probe and the round trip to the public address trust it when the file exists.
    tls_internal_ca_file: Path = Path("/internal-ca/root.crt")
    # ADR 0083: the host's switch for logins through organisation providers. Class B: it opens
    # a new trust boundary the host team agrees to; off routes every login to the platform
    # provider and ends the sessions of organisation providers.
    organisation_idps_enabled: bool = False
    # ADR 0072: the certificate source of the bundled proxy, managed in the portal.
    tls_certificate_source: Literal["acme", "own"] = "acme"
    tls_proxy_bundled: bool = False
    tls_portal_certificate_dir: Path = Path("portal-certs")
    # ADR 0129 step 2: the bundled proxy's settings from the portal (class C), which the proxy
    # applies within the floor of the host's proxy.env, and the volume of its report (class B).
    # The lower bounds are the proxy's own (deploy/proxy/entrypoint.sh): a value locked in web's
    # environment below them would make the proxy refuse the whole document.
    proxy_untrusted_networks: str = Field(default="", max_length=1600)
    proxy_read_header_timeout_seconds: int = Field(default=10, ge=2, le=3600)
    proxy_read_body_timeout_seconds: int = Field(default=30, ge=10, le=3600)
    proxy_write_timeout_seconds: int = Field(default=60, ge=10, le=3600)
    proxy_idle_timeout_seconds: int = Field(default=120, ge=10, le=3600)
    # Class C: the WAF's mode above the host's floor PROXY_MIN_WAF_MODE (ADR 0129 step 4); the
    # portal can only raise it, so off is no choice here.
    proxy_waf_mode: Literal["detect", "block"] = "detect"
    # Class C: a security event when one caller has more WAF findings than this within the
    # period (ADR 0129 step 4).
    waf_burst_findings: int = Field(default=30, ge=5, le=1000)
    waf_burst_minutes: int = Field(default=5, ge=1, le=60)
    # Class C: the proxy's latest log lines on System status (ADR 0129 step 3).
    proxy_log_lines_shown: int = Field(default=20, ge=5, le=100)
    proxy_status_dir: Path = Path("proxy-status")
    # Class C: the worker checks every group with a Webex host whose latest integration check
    # is older than this many hours, and records a system event on failure (ADR 0065 step 2).
    integration_check_interval_hours: int = Field(default=24, ge=1, le=168)
    # Class C (ADR 0139 point 7): how old the latest group check may be before a group with video
    # stops taking bookings until the worker has checked it again. Never below the check interval
    # (``app.policies.chain_max_age``), so a slow interval cannot close every group.
    chain_check_max_age_hours: int = Field(default=48, ge=1, le=168)
    # Class D organisation (ADR 0139 point 8): what happens to a booking for a group with video
    # whose chain is down: ``refuse`` it, or ``book_and_warn`` (take it, leave a trace for the
    # planners). Switching the check itself off is not a setting.
    video_unavailable_policy: Literal["refuse", "book_and_warn"] = "refuse"
    # Class C (ADR 0139 point 9): how often the worker tries to make a meeting that failed after
    # the booking was taken, before it reports the failure to the planners.
    meeting_retry_attempts: int = Field(default=3, ge=1, le=10)
    # Class C (ADR 0139 point 12): how often the worker runs the synthetic booking of the test
    # group, besides once after every update.
    flow_check_interval_hours: int = Field(default=24, ge=1, le=168)
    # Class B, tied to the host (ADR 0139 point 11): the test group the worker books, the test
    # address its mail goes to and the mailbox API that holds it. Empty switches the run off:
    # only an environment with a test group and a test mailbox has them.
    flow_check_group: str | None = None
    flow_check_email: str | None = None
    flow_check_mail_url: str | None = None
    # Class C: how long the group check waits for the webhook events of its probe work item
    # (ADR 0082 point 2).
    integration_probe_timeout_seconds: int = Field(default=60, ge=10, le=300)
    # Class C: how many days of staff sessions the group check of a conversation task looks at
    # for a login to the messaging channel (ADR 0123 step 7d).
    contact_center_check_session_days: int = Field(default=7, ge=1, le=30)
    # Class C (ADR 0082 points 6 and 7): how often the worker reconciles stale tasks and
    # recomputes the health of the connections, how long a task may go without a change, and
    # the health thresholds.
    task_reconcile_interval_minutes: int = Field(default=5, ge=1, le=60)
    task_reconcile_after_minutes: int = Field(default=10, ge=1, le=120)
    # Class C (ADR 0121 step 6b): a contact-center attempt whose create had an unknown outcome
    # is fenced, and its request goes to the own queue, after this many minutes.
    contact_center_reconcile_minutes: int = Field(default=10, ge=2, le=120)
    integration_health_window_minutes: int = Field(default=15, ge=5, le=120)
    integration_degraded_failure_percent: int = Field(default=25, ge=1, le=100)
    integration_down_failure_percent: int = Field(default=75, ge=1, le=100)
    integration_recovery_minutes: int = Field(default=10, ge=1, le=120)
    # Class C (ADR 0082 point 9): a lasting alert is sent to its targets again at this interval.
    alert_repeat_hours: int = Field(default=4, ge=1, le=168)
    # Class C (ADR 0156): how long a signal, which has no end of its own, stays an open alert.
    signal_open_hours: int = Field(default=24, ge=1, le=168)
    # ADR 0158: how many of the newest events per kind the alerts are worked out from.
    alert_events_read: int = Field(default=200, ge=50, le=2000)
    # ADR 0162: how long a recipient's word that the alerts arrive counts before it is asked again.
    alert_recipient_confirm_days: int = Field(default=180, ge=30, le=365)
    # ADR 0158: one signal per machine client per this many minutes for a leaked credential.
    api_misuse_alert_minutes: int = Field(default=60, ge=5, le=1440)

    @property
    def takes_change_requests(self) -> bool:
        """Whether a bot's change requests are on (ADR 0023 step 2).

        The deployment runs the machine API and the organisation switched them on; read on an
        organisation's settings.
        """
        return self.agent_api_enabled and self.agent_change_requests_enabled

    @model_validator(mode="after")
    def _cross_field_rules(self) -> "Settings":
        """Refuse values that are each valid but not together."""
        problem = self.cross_field_problem()
        if problem:
            raise ValueError(problem)
        return self

    def health_policy(self) -> HealthPolicy:
        """Return the thresholds of the connection health (ADR 0082 point 7)."""
        return HealthPolicy(
            timedelta(minutes=self.integration_health_window_minutes),
            self.integration_degraded_failure_percent,
            self.integration_down_failure_percent,
            timedelta(minutes=self.integration_recovery_minutes),
        )

    def cross_field_problem(self) -> str | None:
        """Return the first rule that combined values break, or ``None``.

        Also checked on the effective settings once portal values apply (ADR 0042 §4).
        """
        if self.storage_critical_free_percent >= self.storage_low_free_percent:
            return "STORAGE_CRITICAL_FREE_PERCENT must be below STORAGE_LOW_FREE_PERCENT"
        if self.planner_rebook_reminder_days >= self.planner_rebook_days:
            return "PLANNER_REBOOK_REMINDER_DAYS must be below PLANNER_REBOOK_DAYS"
        if self.reschedule_proposal_reminder_hours >= self.reschedule_proposal_confirm_hours:
            return (
                "RESCHEDULE_PROPOSAL_REMINDER_HOURS must be below RESCHEDULE_PROPOSAL_CONFIRM_HOURS"
            )
        if self.integration_down_failure_percent < self.integration_degraded_failure_percent:
            return (
                "INTEGRATION_DOWN_FAILURE_PERCENT must not be below "
                "INTEGRATION_DEGRADED_FAILURE_PERCENT"
            )
        if self.queue_wait_target_minutes > self.queue_wait_warning_minutes:
            return "QUEUE_WAIT_TARGET_MINUTES must not be above QUEUE_WAIT_WARNING_MINUTES"
        if (self.web_tls_cert_file is None) != (self.web_tls_key_file is None):
            return "WEB_TLS_CERT_FILE and WEB_TLS_KEY_FILE must be set together"
        if (
            self.smtp_host
            and self.smtp_username
            and not (self.smtp_starttls or self.smtp_implicit_tls)
        ):
            return "SMTP_USERNAME needs SMTP_STARTTLS or SMTP_TLS"
        if self.environment == "prod" and self.call_page_held:
            return CALL_PAGE_HELD
        return self._operations_client_problem()

    def _operations_client_problem(self) -> str | None:
        """Return why the operations client cannot be registered as declared (ADR 0159)."""
        try:
            _ = self.operations_client
        except ValueError as problem:
            return str(problem)
        return None

    @property
    def operations_client(self) -> Declaration | None:
        """The operations client this host declares, if any (ADR 0159).

        With ``AGENT_API_ENABLED`` off it is declared but nothing can reach it: that switch is an
        emergency stop, so it must never keep the installation from starting.

        Raises:
            ValueError: When it is declared wrongly; ``Settings`` refuses that at start-up.
        """
        if self.operations_client_secret is None:
            return None
        return declaration_of(
            self.operations_client_secret.get_secret_value(), self.operations_client_networks
        )

    @field_validator("rate_limit_storage_uri")
    @classmethod
    def _known_storage_scheme(cls, value: SecretStr | None) -> SecretStr | None:
        """Refuse a rate-limit store the limits library has no adapter for (ADR 0036)."""
        if value is None:
            return None
        scheme = value.get_secret_value().partition(":")[0]
        if scheme not in SCHEMES:
            raise ValueError("rate_limit_storage_uri names an unknown store")
        return value

    @field_validator("database_url", mode="before")
    @classmethod
    def _database_url_secret(cls, value: object) -> object:
        """Keep the URL a ``DatabaseUrl`` (hidden repr) and refuse one that picks TLS itself."""
        if isinstance(value, SecretStr):
            value = value.get_secret_value()
        if not isinstance(value, str):
            return value
        url = DatabaseUrl(value)
        if tls_parameters(url):
            raise ValueError(
                "DATABASE_URL must not set ssl options; TLS follows the host (ADR 0143)"
            )
        return url

    @field_validator("tenancy_mode", mode="before")
    @classmethod
    def _empty_tenancy_is_single(cls, value: object) -> object:
        """Read an empty ``TENANCY_MODE=`` as the default, ``single`` (ADR 0138).

        The installer accepts it as not stated, so the application does too.
        """
        if isinstance(value, str) and not value.strip():
            return TenancyMode.SINGLE
        return value

    @field_validator("hosting_country", mode="before")
    @classmethod
    def _valid_country(cls, value: object) -> object:
        """Refuse a ``HOSTING_COUNTRY`` that is no known ISO 3166-1 region (ADR 0138).

        Empty or blank means not stated and is kept as ``None``; lower case is read as upper
        case. The regions are those of ``PHONE_DEFAULT_REGION`` (``PHONE_REGIONS``).
        """
        if value is None:
            return None
        country = value.strip().upper() if isinstance(value, str) else ""
        if isinstance(value, str) and not country:
            return None
        if country not in PHONE_REGIONS:
            raise ValueError("HOSTING_COUNTRY must be empty or a known ISO 3166-1 region")
        return country

    @field_validator("update_window")
    @classmethod
    def _valid_window(cls, value: str) -> str:
        """Refuse an ``UPDATE_WINDOW`` that is no list of weekly ranges (ADR 0116)."""
        if not valid_window(value):
            raise ValueError("UPDATE_WINDOW needs ranges like 'mon 02:00-04:00, sat 01:00-05:00'")
        return value

    @field_validator("update_line")
    @classmethod
    def _valid_line(cls, value: str) -> str:
        """Refuse an ``UPDATE_LINE`` that is neither empty nor ``X.Y`` (ADR 0116)."""
        if not valid_line(value):
            raise ValueError("UPDATE_LINE must be empty or a minor such as 1.4")
        return value

    @field_validator("privacy_statement_url")
    @classmethod
    def _valid_privacy_url(cls, value: str | None) -> str | None:
        """Refuse a ``PRIVACY_STATEMENT_URL`` that is no https address (ADR 0123 step 6b).

        Empty means no link and is kept as ``None``; the rule is ``app.domain.privacy_statement``.
        """
        if not value:
            return None
        if not valid_privacy_url(value):
            raise ValueError(
                "PRIVACY_STATEMENT_URL must be empty or an https address of a host name, at "
                "most 2,048 characters"
            )
        return value

    @field_validator("trial_call_host_email", "trial_call_site")
    @classmethod
    def _valid_trial_account(cls, value: str | None, info: ValidationInfo) -> str | None:
        """Refuse a trial account or site of another shape (ADR 0164); empty is ``None``."""
        if not value:
            return None
        host = info.field_name == "trial_call_host_email"
        if not (valid_trial_host if host else valid_trial_site)(value):
            raise ValueError(
                "TRIAL_CALL_HOST_EMAIL must be an email address and TRIAL_CALL_SITE a site's host "
                "name such as trial.webex.com"
            )
        return value

    @field_validator("min_upgrade_from")
    @classmethod
    def _valid_stop(cls, value: str) -> str:
        """Refuse a ``MIN_UPGRADE_FROM`` that is neither empty nor a release ``X.Y.Z``."""
        if value and not valid_release(value):
            raise ValueError("MIN_UPGRADE_FROM must be empty or a release such as 1.0.0")
        return value

    @model_validator(mode="after")
    def _production_requirements(self) -> "Settings":
        """In production, refuse to start with development defaults."""
        problems = self.production_problems()
        if self.environment == "prod" and problems:
            raise ValueError(problems[0].message)
        return self

    def production_problems(self) -> list["ProductionProblem"]:
        """Return what production would refuse, in the words of the start-up check.

        Production never starts with any of these; *System status* shows them for a
        development or test installation (ADR 0042 §11).
        """
        found: list[ProductionProblem] = []

        def check(failed: bool, code: str, variable: str, message: str) -> None:
            if failed:
                found.append(ProductionProblem(code, variable, message))

        check(
            dialect(self.database_url) == POSTGRESQL,
            "database_postgresql",
            "DATABASE_URL",
            "PostgreSQL is not allowed in production until backup and retention by the database "
            "service are built (ADR 0143 step 5)",
        )
        check(
            self.simulator_enabled,
            "simulator_enabled",
            "SIMULATOR_ENABLED",
            "SIMULATOR_ENABLED is not allowed in production",
        )
        shared = self.tenancy_mode is TenancyMode.SHARED
        check(
            shared and bool(OPEN_STEPS),
            "tenancy_shared_unfinished",
            "TENANCY_MODE",
            "TENANCY_MODE=shared is not allowed in production until ADR 0138 is built",
        )
        check(
            shared and not hosting_allows_shared(self.hosting_country),
            "tenancy_hosting_country",
            "HOSTING_COUNTRY",
            "TENANCY_MODE=shared needs HOSTING_COUNTRY in the European Union (ADR 0138)",
        )
        check(
            self.evaluation_signup_enabled,
            "evaluation_signup_enabled",
            "EVALUATION_SIGNUP_ENABLED",
            "EVALUATION_SIGNUP_ENABLED is not allowed in production (ADR 0137)",
        )
        check(
            self.update_channel != "release",
            "update_channel",
            "UPDATE_CHANNEL",
            "UPDATE_CHANNEL must be release in production (ADR 0059)",
        )
        check(
            self.update_auto_apply and not self.update_window.strip(),
            "update_auto_apply",
            "UPDATE_AUTO_APPLY",
            "UPDATE_AUTO_APPLY needs UPDATE_WINDOW in production (ADR 0116)",
        )
        check(
            self.management_token_key is None,
            "management_token_key",
            "MANAGEMENT_TOKEN_KEY",
            "MANAGEMENT_TOKEN_KEY is required in production",
        )
        check(
            not self.public_base_url.startswith("https://"),
            "public_base_url",
            "PUBLIC_BASE_URL",
            "PUBLIC_BASE_URL must use https in production",
        )
        check(
            self.session_secret is None,
            "session_secret",
            "SESSION_SECRET",
            "SESSION_SECRET is required in production",
        )
        check(
            self.call_page_held,
            "embedded_call_held",
            "EMBEDDED_CALL_PRODUCTION_ALLOWED",
            CALL_PAGE_HELD,
        )
        for name in type(self).model_fields:
            value = getattr(self, name)
            check(
                isinstance(value, SecretStr)
                and value.get_secret_value().startswith(DEV_ONLY_SECRET_PREFIX),
                "dev_placeholder",
                name.upper(),
                f"{name.upper()} holds a development placeholder",
            )
        check(
            self.webhook_base_url is not None and not self.webhook_base_url.startswith("https://"),
            "webhook_base_url",
            "WEBHOOK_BASE_URL",
            "WEBHOOK_BASE_URL must use https in production",
        )
        check(
            self.webex_client_id is not None
            and (
                self.webex_client_secret is None
                or self.webex_refresh_token is None
                or self.settings_encryption_key is None
            ),
            "webex_incomplete",
            "WEBEX_CLIENT_ID",
            "Webex needs WEBEX_CLIENT_SECRET, WEBEX_REFRESH_TOKEN and "
            "SETTINGS_ENCRYPTION_KEY in production",
        )
        check(
            self.oidc_discovery_url is not None
            and (
                not (
                    self.oidc_discovery_url.startswith("https://")
                    # ADR 0125: the bundled provider's internal hop, a recorded exception.
                    or bundled_idp_hop(self.oidc_discovery_url, self.oidc_issuer)
                )
                or self.oidc_client_secret is None
            ),
            "oidc_incomplete",
            "OIDC_DISCOVERY_URL",
            "OIDC needs an https discovery URL, or the bundled provider's internal one with an "
            "https OIDC_ISSUER, and a client secret",
        )
        return found

    @property
    def login_values(self) -> dict[str, str]:
        """The login mapping settings by key (ADR 0042 §8), for ``claim_mapping``."""
        return {key: str(getattr(self, key)) for key in LOGIN_KEYS}

    @property
    def event_retention(self) -> EventRetention:
        """How long each category of audit event is kept (ADR 0040, part 4)."""
        return EventRetention(
            audit=timedelta(days=self.audit_retention_days),
            system=timedelta(days=self.system_event_retention_days),
            security=timedelta(days=self.security_event_retention_days),
            diagnostic=timedelta(days=self.diagnostic_event_retention_days),
            requests=timedelta(days=self.integration_request_retention_days),
        )

    @property
    def event_envelope(self) -> Envelope:
        """Release and installation name for every log line and event record (ADR 0040)."""
        return Envelope(self.app_version, self.installation_name)

    @property
    def web_tls_enabled(self) -> bool:
        """Whether web serves HTTPS to the proxy (``WEB_TLS_CERT_FILE`` and ``..._KEY_FILE``)."""
        return self.web_tls_cert_file is not None and self.web_tls_key_file is not None

    @property
    def smtp_fallback_plaintext(self) -> bool:
        """Whether the mail fallback (``SMTP_HOST``) would send without TLS (ADR 0091)."""
        return bool(self.smtp_host) and not (self.smtp_starttls or self.smtp_implicit_tls)

    @property
    def call_page_held(self) -> bool:
        """Whether the call page is switched on without the host's record of ADR 0123 point 18.

        Production refuses it, at start and when the portal saves it; elsewhere *System status*
        lists it with what production refuses.
        """
        return self.embedded_call_enabled and not self.embedded_call_production_allowed

    @property
    def held_portal_values(self) -> dict[str, frozenset[object]]:
        """Return the portal values this installation holds back, by key.

        In production the call page's switch, stored in the portal, does not apply without the
        host's record of ADR 0123 point 18: that one value is ignored and flagged, and every
        other portal value still applies.
        """
        if self.environment == "prod" and not self.embedded_call_production_allowed:
            return {"embedded_call_enabled": frozenset({True})}
        return {}

    @property
    def smtp_plaintext_allowed(self) -> bool:
        """Whether mail without TLS may go out: outside production, or by the host's decision.

        The one home of the rule of ADR 0091 point 4: in production only the host setting
        ``SMTP_PLAINTEXT_RELAY_ALLOWED`` allows a relay without TLS.
        """
        return self.environment != "prod" or self.smtp_plaintext_relay_allowed

    @property
    def smtp_implicit_tls(self) -> bool:
        """Whether the mail fallback opens a TLS connection: ``SMTP_TLS`` or port 465."""
        return self.smtp_tls or self.smtp_port == SMTPS_PORT

    @property
    def webhook_base(self) -> str:
        """Base URL the platforms call back on: ``WEBHOOK_BASE_URL`` or ``PUBLIC_BASE_URL``."""
        return (self.webhook_base_url or self.public_base_url).rstrip("/")

    @property
    def lab(self) -> bool:
        """Whether this is a development or test installation, anything but production.

        The one rule for where a stand-in on an internal host is allowed instead of a public
        one (the outbound guard, ADR 0083 point 8 and ADR 0124 point 12). Production never.
        """
        return self.environment != "prod"

    @property
    def video_configured(self) -> bool:
        """Whether the Webex Service App is configured (meetings can be created)."""
        return bool(self.webex_client_id and self.webex_client_secret and self.webex_refresh_token)

    @property
    def dispatch_configured(self) -> bool:
        """Whether WxCC work items can be created (Service App plus the WxCC API host)."""
        return self.video_configured and bool(self.wxcc_api_base_url)

    @field_validator("update_repository")
    @classmethod
    def _repository_is_owner_and_name(cls, value: str | None) -> str | None:
        """Accept only ``owner/name``: it becomes part of an API URL."""
        if value is not None and (
            not _REPOSITORY.fullmatch(value) or {".", ".."} & set(value.split("/"))
        ):
            raise ValueError("UPDATE_REPOSITORY must be owner/name")
        return value

    @field_validator("update_index_url")
    @classmethod
    def _index_is_https_or_a_file(cls, value: str | None) -> str | None:
        """Accept an https address or an absolute ``file:///`` path without ``..``."""
        if not value:
            return None
        if value.startswith("https://") and len(value) > len("https://"):
            return value
        if value.startswith("file:///") and ".." not in value.split("/"):
            return value
        raise ValueError("UPDATE_INDEX_URL must be an https:// address or a file:/// path")

    @field_validator("keycloak_admin_url")
    @classmethod
    def _realm_admin_url(cls, value: str | None) -> str | None:
        """Accept only the admin API of one realm: the portal derives the token URL from it."""
        if value and not ADMIN_URL_PATTERN.match(value.rstrip("/")):
            raise ValueError("KEYCLOAK_ADMIN_URL must end in /admin/realms/<realm>")
        return value or None

    @field_validator("bundled_idp_login_suffix")
    @classmethod
    def _suffix_is_a_domain(cls, value: str) -> str:
        """Accept only a lower-case domain of two to ten labels (ADR 0106 point 5)."""
        if not valid_suffix(value):
            raise ValueError("BUNDLED_IDP_LOGIN_SUFFIX must be a lower-case domain name")
        return value

    @field_validator(
        "management_token_key_previous", "settings_encryption_key_previous", mode="before"
    )
    @classmethod
    def _empty_previous_key_is_unset(cls, value: object) -> object:
        """Treat an empty previous key as unset: compose files pass ``KEY=`` when unused."""
        return None if value == "" else value

    @field_validator("management_token_key_previous", "settings_encryption_key_previous")
    @classmethod
    def _previous_key_is_long_enough(
        cls, value: SecretStr | None, info: ValidationInfo
    ) -> SecretStr | None:
        """Refuse a previous key shorter than 32 bytes (ADR 0094); the message names no value."""
        if value is not None and len(value.get_secret_value().encode()) < MIN_PREVIOUS_KEY_BYTES:
            raise ValueError(f"{str(info.field_name).upper()} must be at least 32 bytes")
        return value

    @field_validator("webhook_source_networks_video", "webhook_source_networks_contact_center")
    @classmethod
    def _networks_are_networks(cls, value: str, info: ValidationInfo) -> str:
        """Accept only a list of source networks; the message names no value (ADR 0124)."""
        if not valid_source_networks(value):
            raise ValueError(
                f"{str(info.field_name).upper()} must be at most {MAX_WEBHOOK_NETWORKS} networks,"
                " none of which lets a whole address family in"
            )
        return value

    @field_validator("proxy_untrusted_networks")
    @classmethod
    def _proxy_networks_are_networks(cls, value: str) -> str:
        """Accept only a list of networks; the message names no value (ADR 0129 step 2)."""
        if not valid_networks(value):
            raise ValueError(
                f"PROXY_UNTRUSTED_NETWORKS must be at most {MAX_NETWORKS} addresses or networks"
            )
        return value

    @property
    def approval_policy(self) -> ApprovalPolicy:
        """Who approves a heavy change, and how long it waits (ADR 0162 step 4)."""
        return ApprovalPolicy.of(
            self.heavy_change_approval, self.heavy_change_wait_hours, self.heavy_change_open_days
        )

    @field_validator("phone_default_region")
    @classmethod
    def _known_phone_region(cls, value: str) -> str:
        """Accept only a region the phone number library knows (ADR 0055)."""
        if value not in PHONE_REGIONS:
            raise ValueError("PHONE_DEFAULT_REGION must be a known ISO 3166-1 region")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        """Accept ``debug`` as well as ``DEBUG``."""
        return value.upper() if isinstance(value, str) else value
