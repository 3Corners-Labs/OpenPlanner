"""Catalogue keys of the settings screens (ADR 0042), written out literally.

Keeping every key literal lets the catalogue test check that each one exists in Dutch and
English. A test checks ``SETTING_LABELS`` against the registry: one label per setting the
portal shows (class C and D), at the key the registry names.
"""

from app.domain.platform_settings import Source
from app.domain.settings_registry import SettingClass, Topic
from app.domain.tls import Finding

SETTING_LABELS: dict[str, str] = {
    "log_level": "settings.field.log_level.label",
    "worker_poll_seconds": "settings.field.worker_poll_seconds.label",
    "queue_refresh_seconds": "settings.field.queue_refresh_seconds.label",
    "overview_live_enabled": "settings.field.overview_live_enabled.label",
    "overview_poll_seconds": "settings.field.overview_poll_seconds.label",
    "overview_max_widgets": "settings.field.overview_max_widgets.label",
    "trial_entry_wait_minutes": "settings.field.trial_entry_wait_minutes.label",
    "queue_wait_warning_minutes": "settings.field.queue_wait_warning_minutes.label",
    "queue_wait_target_minutes": "settings.field.queue_wait_target_minutes.label",
    "booking_wave_minimum": "settings.field.booking_wave_minimum.label",
    "booking_wave_factor": "settings.field.booking_wave_factor.label",
    "meeting_status_refresh_seconds": "settings.field.meeting_status_refresh_seconds.label",
    "maintenance_cache_seconds": "settings.field.maintenance_cache_seconds.label",
    "maintenance_retry_after_seconds": "settings.field.maintenance_retry_after_seconds.label",
    "maintenance_alert_hours": "settings.field.maintenance_alert_hours.label",
    "maintenance_alert_repeat_hours": "settings.field.maintenance_alert_repeat_hours.label",
    "tls_check_interval_hours": "settings.field.tls_check_interval_hours.label",
    "tls_expiry_warning_days": "settings.field.tls_expiry_warning_days.label",
    "tls_alert_repeat_hours": "settings.field.tls_alert_repeat_hours.label",
    "tls_certificate_source": "settings.field.tls_certificate_source.label",
    "integration_check_interval_hours": "settings.field.integration_check_interval_hours.label",
    "chain_check_max_age_hours": "settings.field.chain_check_max_age_hours.label",
    "flow_check_interval_hours": "settings.field.flow_check_interval_hours.label",
    "meeting_retry_attempts": "settings.field.meeting_retry_attempts.label",
    "video_unavailable_policy": "settings.field.video_unavailable_policy.label",
    "integration_probe_timeout_seconds": "settings.field.integration_probe_timeout_seconds.label",
    "contact_center_check_session_days": "settings.field.contact_center_check_session_days.label",
    "alert_repeat_hours": "settings.field.alert_repeat_hours.label",
    "alert_recipient_confirm_days": "settings.field.alert_recipient_confirm_days.label",
    "alert_events_read": "settings.field.alert_events_read.label",
    "api_misuse_alert_minutes": "settings.field.api_misuse_alert_minutes.label",
    "signal_open_hours": "settings.field.signal_open_hours.label",
    "task_reconcile_interval_minutes": "settings.field.task_reconcile_interval_minutes.label",
    "task_reconcile_after_minutes": "settings.field.task_reconcile_after_minutes.label",
    "contact_center_reconcile_minutes": "settings.field.contact_center_reconcile_minutes.label",
    "integration_health_window_minutes": "settings.field.integration_health_window_minutes.label",
    "integration_degraded_failure_percent": (
        "settings.field.integration_degraded_failure_percent.label"
    ),
    "integration_down_failure_percent": "settings.field.integration_down_failure_percent.label",
    "integration_recovery_minutes": "settings.field.integration_recovery_minutes.label",
    "job_overdue_minutes": "settings.field.job_overdue_minutes.label",
    "staff_invite_expiry_days": "settings.field.staff_invite_expiry_days.label",
    "staff_directory_enabled": "settings.field.staff_directory_enabled.label",
    "bundled_idp_login_suffix": "settings.field.bundled_idp_login_suffix.label",
    "staff_last_seen_interval_seconds": "settings.field.staff_last_seen_interval_seconds.label",
    "staff_retention_days": "settings.field.staff_retention_days.label",
    "system_event_retention_days": "settings.field.system_event_retention_days.label",
    "group_erase_after_days": "settings.field.group_erase_after_days.label",
    "integration_request_retention_days": (
        "settings.field.integration_request_retention_days.label"
    ),
    "audit_retention_days": "settings.field.audit_retention_days.label",
    "booking_row_retention_days": "settings.field.booking_row_retention_days.label",
    "reporting_enabled": "settings.field.reporting_enabled.label",
    "reporting_event_retention_days": "settings.field.reporting_event_retention_days.label",
    "reporting_retention_months": "settings.field.reporting_retention_months.label",
    "reporting_min_cell_size": "settings.field.reporting_min_cell_size.label",
    "reporting_org_min_cell_size": "settings.field.reporting_org_min_cell_size.label",
    "reporting_staff_view_enabled": "settings.field.reporting_staff_view_enabled.label",
    "reporting_wallboard_refresh_seconds": "settings.field.reporting_wallboard_refresh_seconds.label",  # noqa: E501
    "reporting_wallboard_wait_alert_minutes": "settings.field.reporting_wallboard_wait_alert_minutes.label",  # noqa: E501
    "contact_center_queue_service_level_seconds": "settings.field.contact_center_queue_service_level_seconds.label",  # noqa: E501
    "contact_center_queue_max_wait_seconds": "settings.field.contact_center_queue_max_wait_seconds.label",  # noqa: E501
    "contact_center_agent_capacity_form": "settings.field.contact_center_agent_capacity_form.label",  # noqa: E501
    "contact_center_agent_capacity_conversation": "settings.field.contact_center_agent_capacity_conversation.label",  # noqa: E501
    "reporting_wallboard_display_links_enabled": "settings.field.reporting_wallboard_display_links_enabled.label",  # noqa: E501
    "reporting_wallboard_link_networks": "settings.field.reporting_wallboard_link_networks.label",
    "reporting_wallboard_link_pin_default": "settings.field.reporting_wallboard_link_pin_default.label",  # noqa: E501
    "reporting_wallboard_link_max_days": "settings.field.reporting_wallboard_link_max_days.label",
    "reporting_usage_events_to_log": "settings.field.reporting_usage_events_to_log.label",
    "reporting_export_max_rows": "settings.field.reporting_export_max_rows.label",
    "reporting_export_max_days": "settings.field.reporting_export_max_days.label",
    "reporting_api_page_size": "settings.field.reporting_api_page_size.label",
    "reporting_api_rate_per_minute": "settings.field.reporting_api_rate_per_minute.label",
    "reporting_digest_send_hour": "settings.field.reporting_digest_send_hour.label",
    "reporting_digest_include_numbers": "settings.field.reporting_digest_include_numbers.label",
    "reporting_digest_late_hours": "settings.field.reporting_digest_late_hours.label",
    "reporting_digest_max_subscriptions": "settings.field.reporting_digest_max_subscriptions.label",
    "reporting_rollup_interval_minutes": "settings.field.reporting_rollup_interval_minutes.label",
    "security_event_retention_days": "settings.field.security_event_retention_days.label",
    "diagnostic_event_retention_days": "settings.field.diagnostic_event_retention_days.label",
    "diagnostic_mode_hours": "settings.field.diagnostic_mode_hours.label",
    "trace_level_max_hours": "settings.field.trace_level_max_hours.label",
    "sql_slow_ms": "settings.field.sql_slow_ms.label",
    "database_lock_timeout_ms": "settings.field.database_lock_timeout_ms.label",
    "database_statement_timeout_s": "settings.field.database_statement_timeout_s.label",
    "database_idle_in_transaction_timeout_s": (
        "settings.field.database_idle_in_transaction_timeout_s.label"
    ),
    "log_ship_batch_size": "settings.field.log_ship_batch_size.label",
    "log_ship_flush_seconds": "settings.field.log_ship_flush_seconds.label",
    "log_ship_timeout_seconds": "settings.field.log_ship_timeout_seconds.label",
    "log_ship_queue_size": "settings.field.log_ship_queue_size.label",
    "log_ship_backoff_max_seconds": "settings.field.log_ship_backoff_max_seconds.label",
    "security_event_window_minutes": "settings.field.security_event_window_minutes.label",
    "security_event_max_sources": "settings.field.security_event_max_sources.label",
    "audit_export_max_rows": "settings.field.audit_export_max_rows.label",
    "audit_export_max_days": "settings.field.audit_export_max_days.label",
    "max_font_unpacked_bytes": "settings.field.max_font_unpacked_bytes.label",
    "max_instruction_video_bytes": "settings.field.max_instruction_video_bytes.label",
    "text_import_max_mb": "settings.field.text_import_max_mb.label",
    "languages_max": "settings.field.languages_max.label",
    "configuration_package_max_mb": "settings.field.configuration_package_max_mb.label",
    "configuration_apply_max_changes": "settings.field.configuration_apply_max_changes.label",
    "configuration_review_minutes": "settings.field.configuration_review_minutes.label",
    "embedding_max_origins": "settings.field.embedding_max_origins.label",
    "load_p95_warn_ms": "settings.field.load_p95_warn_ms.label",
    "load_retention_days": "settings.field.load_retention_days.label",
    "storage_low_free_percent": "settings.field.storage_low_free_percent.label",
    "storage_critical_free_percent": "settings.field.storage_critical_free_percent.label",
    "database_max_mb": "settings.field.database_max_mb.label",
    "rate_limit_bookings": "settings.field.rate_limit_bookings.label",
    "rate_limit_reads": "settings.field.rate_limit_reads.label",
    "rate_limit_unknown_links": "settings.field.rate_limit_unknown_links.label",
    "rate_limit_agent_tokens": "settings.field.rate_limit_agent_tokens.label",
    "rate_limit_webhook_per_minute": "settings.field.rate_limit_webhook_per_minute.label",
    "webhook_source_networks_video": "settings.field.webhook_source_networks_video.label",
    "webhook_source_networks_contact_center": (
        "settings.field.webhook_source_networks_contact_center.label"
    ),
    "webhook_refusal_alert_count": "settings.field.webhook_refusal_alert_count.label",
    "proxy_untrusted_networks": "settings.field.proxy_untrusted_networks.label",
    "proxy_read_header_timeout_seconds": "settings.field.proxy_read_header_timeout_seconds.label",
    "proxy_read_body_timeout_seconds": "settings.field.proxy_read_body_timeout_seconds.label",
    "proxy_write_timeout_seconds": "settings.field.proxy_write_timeout_seconds.label",
    "proxy_idle_timeout_seconds": "settings.field.proxy_idle_timeout_seconds.label",
    "proxy_log_lines_shown": "settings.field.proxy_log_lines_shown.label",
    "proxy_waf_mode": "settings.field.proxy_waf_mode.label",
    "waf_burst_findings": "settings.field.waf_burst_findings.label",
    "waf_burst_minutes": "settings.field.waf_burst_minutes.label",
    "webhook_secret_overlap_minutes": "settings.field.webhook_secret_overlap_minutes.label",
    "rate_limit_agent_calls": "settings.field.rate_limit_agent_calls.label",
    "admin_session_hours": "settings.field.admin_session_hours.label",
    "admin_reauth_minutes": "settings.field.admin_reauth_minutes.label",
    "admin_idle_minutes": "settings.field.admin_idle_minutes.label",
    "admin_max_sessions_per_person": "settings.field.admin_max_sessions_per_person.label",
    "heavy_change_approval": "settings.field.heavy_change_approval.label",
    "heavy_change_wait_hours": "settings.field.heavy_change_wait_hours.label",
    "heavy_change_open_days": "settings.field.heavy_change_open_days.label",
    "oidc_role_claim": "settings.field.oidc_role_claim.label",
    "oidc_organisation_claim": "settings.field.oidc_organisation_claim.label",
    "oidc_group_claim": "settings.field.oidc_group_claim.label",
    "oidc_role_superuser": "settings.field.oidc_role_superuser.label",
    "oidc_role_org_admin": "settings.field.oidc_role_org_admin.label",
    "oidc_role_group_admin": "settings.field.oidc_role_group_admin.label",
    "oidc_role_auditor": "settings.field.oidc_role_auditor.label",
    "oidc_role_agent": "settings.field.oidc_role_agent.label",
    "oidc_entitlement_claim": "settings.field.oidc_entitlement_claim.label",
    "oidc_entitlement_prefix": "settings.field.oidc_entitlement_prefix.label",
    "oidc_entitlements_max_values": "settings.field.oidc_entitlements_max_values.label",
    "idp_mapping_refused_window_days": "settings.field.idp_mapping_refused_window_days.label",
    "idp_max_per_organisation": "settings.field.idp_max_per_organisation.label",
    "idp_domain_grace_days": "settings.field.idp_domain_grace_days.label",
    "idp_domain_recheck_hours": "settings.field.idp_domain_recheck_hours.label",
    "smtp_host": "settings.field.smtp_host.label",
    "smtp_port": "settings.field.smtp_port.label",
    "smtp_starttls": "settings.field.smtp_starttls.label",
    "smtp_tls": "settings.field.smtp_tls.label",
    "smtp_username": "settings.field.smtp_username.label",
    "smtp_password": "settings.field.smtp_password.label",  # nosec B105 - an i18n key
    "mail_from": "settings.field.mail_from.label",
    "mail_domain_recheck_hours": "settings.field.mail_domain_recheck_hours.label",
    "webex_client_id": "settings.field.webex_client_id.label",
    "webex_client_secret": "settings.field.webex_client_secret.label",  # nosec B105 - an i18n key
    "webex_refresh_token": "settings.field.webex_refresh_token.label",  # nosec B105 - an i18n key
    "webex_webhook_secret": "settings.field.webex_webhook_secret.label",  # nosec B105 - an i18n key
    "wxcc_api_base_url": "settings.field.wxcc_api_base_url.label",
    "wxcc_webhook_secret": "settings.field.wxcc_webhook_secret.label",  # nosec B105 - an i18n key
    "webex_webhook_secret_previous": (  # nosec B105 - an i18n key
        "settings.field.webex_webhook_secret_previous.label"
    ),
    "wxcc_webhook_secret_previous": (  # nosec B105 - an i18n key
        "settings.field.wxcc_webhook_secret_previous.label"
    ),
    "update_repository": "settings.field.update_repository.label",
    "update_channel": "settings.field.update_channel.label",
    "update_auto_apply": "settings.field.update_auto_apply.label",
    "update_check_minutes": "settings.field.update_check_minutes.label",
    "update_stalled_minutes": "settings.field.update_stalled_minutes.label",
    "data_migration_batch_rows": "settings.field.data_migration_batch_rows.label",
    "data_migration_retry_minutes": "settings.field.data_migration_retry_minutes.label",
    "update_line": "settings.field.update_line.label",
    "update_window": "settings.field.update_window.label",
    "release_notes_url": "settings.field.release_notes_url.label",
    "update_check_token": "settings.field.update_check_token.label",  # nosec B105 - an i18n key
    "time_format": "settings.field.time_format.label",
    "admin_timezone": "settings.field.admin_timezone.label",
    "product_footer": "settings.field.product_footer.label",
    "staff_dormant_after_days": "settings.field.staff_dormant_after_days.label",
    "staff_auto_suspend_enabled": "settings.field.staff_auto_suspend_enabled.label",
    "staff_auto_suspend_after_days": "settings.field.staff_auto_suspend_after_days.label",
    "shortfall_horizon_days": "settings.field.shortfall_horizon_days.label",
    "treatment_buffer_minutes": "settings.field.treatment_buffer_minutes.label",
    "assignment_start_lease_minutes": "settings.field.assignment_start_lease_minutes.label",
    "request_unresolved_hours": "settings.field.request_unresolved_hours.label",
    "on_demand_admission_lookahead_minutes": (
        "settings.field.on_demand_admission_lookahead_minutes.label"
    ),
    "planner_changes_alert_per_hour": "settings.field.planner_changes_alert_per_hour.label",
    "contact_reveals_login_limit": "settings.field.contact_reveals_login_limit.label",
    "contact_reveals_login_hours": "settings.field.contact_reveals_login_hours.label",
    "contact_reveals_alert_per_hour": "settings.field.contact_reveals_alert_per_hour.label",
    "planner_rebook_days": "settings.field.planner_rebook_days.label",
    "planner_rebook_reminder_days": "settings.field.planner_rebook_reminder_days.label",
    "agent_change_requests_per_hour": "settings.field.agent_change_requests_per_hour.label",
    "agent_change_requests_enabled": "settings.field.agent_change_requests_enabled.label",
    "agent_change_request_minutes": "settings.field.agent_change_request_minutes.label",
    "agent_change_request_cooldown_minutes": (
        "settings.field.agent_change_request_cooldown_minutes.label"
    ),
    "agent_change_request_retention_days": (
        "settings.field.agent_change_request_retention_days.label"
    ),
    "reschedule_proposal_confirm_hours": "settings.field.reschedule_proposal_confirm_hours.label",
    "reschedule_proposal_reminder_hours": "settings.field.reschedule_proposal_reminder_hours.label",
    "reschedule_search_days": "settings.field.reschedule_search_days.label",
    "reschedule_time_tolerance_minutes": "settings.field.reschedule_time_tolerance_minutes.label",
    "personal_data_retention_hours": "settings.field.personal_data_retention_hours.label",
    "closure_max_retention_days": "settings.field.closure_max_retention_days.label",
    "closure_max_notice_days": "settings.field.closure_max_notice_days.label",
    "booking_form_max_custom_fields": "settings.field.booking_form_max_custom_fields.label",
    "max_subjects_per_group": "settings.field.max_subjects_per_group.label",
    "max_skills_per_organisation": "settings.field.max_skills_per_organisation.label",
    "max_capacity_pools_per_organisation": (
        "settings.field.max_capacity_pools_per_organisation.label"
    ),
    "max_flows_per_service": "settings.field.max_flows_per_service.label",
    "phone_default_region": "settings.field.phone_default_region.label",
    "booking_confirm_window_hours": "settings.field.booking_confirm_window_hours.label",
    "booking_confirm_cutoff_hours": "settings.field.booking_confirm_cutoff_hours.label",
    "booking_confirm_reminders": "settings.field.booking_confirm_reminders.label",
    "booking_confirm_min_minutes": "settings.field.booking_confirm_min_minutes.label",
    "participant_link_session_hours": "settings.field.participant_link_session_hours.label",
    "embedded_call_enabled": "settings.field.embedded_call_enabled.label",
    "embedded_call_connect_seconds": "settings.field.embedded_call_connect_seconds.label",
    "embedded_call_connect_attempts": "settings.field.embedded_call_connect_attempts.label",
    "embedded_call_token_per_booking_per_hour": (
        "settings.field.embedded_call_token_per_booking_per_hour.label"
    ),
    "embedded_call_chat_poll_seconds": "settings.field.embedded_call_chat_poll_seconds.label",
    "embedded_call_chat_per_minute": "settings.field.embedded_call_chat_per_minute.label",
    "embedded_call_chat_max_chars": "settings.field.embedded_call_chat_max_chars.label",
    "test_call_echo_seconds": "settings.field.test_call_echo_seconds.label",
    "trial_call_host_email": "settings.field.trial_call_host_email.label",
    "trial_call_site": "settings.field.trial_call_site.label",
    "join_closes_after_minutes": "settings.field.join_closes_after_minutes.label",
    "embedded_call_lobby_late_minutes": ("settings.field.embedded_call_lobby_late_minutes.label"),
    "embedded_call_display_name": "settings.field.embedded_call_display_name.label",
    "embedded_call_staff_name": "settings.field.embedded_call_staff_name.label",
    "embedded_call_webex_option": "settings.field.embedded_call_webex_option.label",
    "privacy_statement_url": "settings.field.privacy_statement_url.label",
}
"""The label of every class C and D setting, by key."""

TOPIC_LABELS: dict[Topic, str] = {
    Topic.BOOTSTRAP: "settings.topic.bootstrap",
    Topic.LOGIN: "settings.topic.login",
    Topic.HOST: "settings.topic.host",
    Topic.SWITCHES: "settings.topic.switches",
    Topic.DEVELOPMENT: "settings.topic.development",
    Topic.OPERATIONS: "settings.topic.operations",
    Topic.RETENTION: "settings.topic.retention",
    Topic.STORAGE: "settings.topic.storage",
    Topic.RATE_LIMITS: "settings.topic.rate_limits",
    Topic.ADMIN_SESSION: "settings.topic.admin_session",
    Topic.LOGIN_MAPPING: "settings.topic.login_mapping",
    Topic.MAIL: "settings.topic.mail",
    Topic.WEBEX: "settings.topic.webex",
    Topic.UPDATES: "settings.topic.updates",
    Topic.DISPLAY: "settings.topic.display",
    Topic.STAFF: "settings.topic.staff",
    Topic.PLANNER: "settings.topic.planner",
    Topic.BOOKING_FORM: "settings.topic.booking_form",
    Topic.CONFIRMATION: "settings.topic.confirmation",
    Topic.PARTICIPANT_LINK: "settings.topic.participant_link",
    Topic.PROXY: "settings.topic.proxy",
    Topic.CONTACT_CENTER: "settings.topic.contact_center",
}
"""The heading of every topic."""

SOURCE_LABELS: dict[Source, str] = {
    Source.DEFAULT: "admin.settings.source.default",
    Source.PORTAL: "admin.settings.source.portal",
    Source.ORGANISATION: "admin.settings.source.organisation",
    Source.ENV: "admin.settings.source.env",
    Source.FILE: "admin.settings.source.file",
}
"""Where a value comes from."""

CLASS_LABELS: dict[SettingClass, str] = {
    SettingClass.BOOTSTRAP: "admin.settings.class.bootstrap",
    SettingClass.DEPLOYMENT: "admin.settings.class.deployment",
    SettingClass.PLATFORM: "admin.settings.class.platform",
    SettingClass.ORGANISATION: "admin.settings.class.organisation",
}
"""The name of every class."""

PROBLEM_LABELS: dict[str, str] = {
    "simulator_enabled": "admin.settings.problem.simulator_enabled",
    "database_postgresql": "admin.settings.problem.database_postgresql",
    "tenancy_shared_unfinished": "admin.settings.problem.tenancy_shared_unfinished",
    "tenancy_hosting_country": "admin.settings.problem.tenancy_hosting_country",
    "evaluation_signup_enabled": "admin.settings.problem.evaluation_signup_enabled",
    "management_token_key": "admin.settings.problem.management_token_key",  # nosec B105 - an i18n key
    "public_base_url": "admin.settings.problem.public_base_url",
    "session_secret": "admin.settings.problem.session_secret",  # nosec B105 - an i18n key
    "dev_placeholder": "admin.settings.problem.dev_placeholder",
    "webhook_base_url": "admin.settings.problem.webhook_base_url",
    "webex_incomplete": "admin.settings.problem.webex_incomplete",
    "oidc_incomplete": "admin.settings.problem.oidc_incomplete",
    "update_channel": "admin.settings.problem.update_channel",
    "update_auto_apply": "admin.settings.problem.update_auto_apply",
    "embedded_call_held": "admin.settings.problem.embedded_call_held",
}
"""What production would refuse, by the code of ``Settings.production_problems``."""

TLS_FINDING_LABELS: dict[Finding, str] = {
    Finding.OK: "admin.settings.tls.finding.ok",
    Finding.EXPIRING: "admin.settings.tls.finding.expiring",
    Finding.EXPIRED: "admin.settings.tls.finding.expired",
    Finding.NOT_YET_VALID: "admin.settings.tls.finding.not_yet_valid",
    Finding.UNTRUSTED: "admin.settings.tls.finding.untrusted",
    Finding.NAME_MISMATCH: "admin.settings.tls.finding.name_mismatch",
    Finding.UNREACHABLE: "admin.settings.tls.finding.unreachable",
    Finding.NOT_HTTPS: "admin.settings.tls.finding.not_https",
}
"""What the certificate check found (ADR 0064), on System status."""

CHOICE_LABELS: dict[str, dict[str, str]] = {
    "heavy_change_approval": {
        "none": "settings.choice.heavy_change_approval.none",
        "two_people": "settings.choice.heavy_change_approval.two_people",
        "one_administrator": "settings.choice.heavy_change_approval.one_administrator",
    },
}
"""The words of a setting's choices; a setting that is not here shows them as they are stored."""
