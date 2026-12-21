"""Which table is configuration and which is state (ADR 0099, from ADR 0089 point 2).

A configuration document (ADR 0099) carries what an admin configured and nothing that
happened. This module is the one place that says which table is which; a test fails when a
table of the model is in neither set, so a new table is classified in the PR that adds it, and
a configuration table needs its mapping in the format (``V1.tables()`` must equal the set).
"""

CONFIGURATION_TABLES = frozenset(
    {
        "alert_targets",
        "api_client_groups",
        "api_clients",
        "api_settings",
        "capacity_pool_skills",
        "capacity_pools",
        "channel_settings",
        "closure_images",
        "closure_scenarios",
        "flow_revision_skills",
        "flow_revisions",
        "group_contact_center",
        "group_contacts",
        "group_form_fields",
        "group_holiday_calendars",
        "group_holiday_open_days",
        "group_texts",
        "groups",
        "holiday_calendars",
        "holidays",
        "identity_provider_domains",
        "identity_provider_keys",
        "identity_providers",
        "integration_credentials",
        "log_destinations",
        "organisation_contacts",
        "organisation_fonts",
        "organisation_holiday_calendars",
        "organisation_instruction",
        "organisation_logos",
        "organisation_origins",
        "organisation_settings",
        "organisation_texts",
        "organisations",
        "platform_settings",
        "pool_staffing_overrides",
        "pool_staffing_rules",
        "reminder_rules",
        "roles",
        "schedule_overrides",
        "schedule_rules",
        "service_flows",
        "settings_version",
        "skills",
        "subject_flow_skills",
        "subject_flows",
    }
)
"""The tables a document carries: everything an admin configured, nothing that happened."""

STATE_TABLES = frozenset(
    {
        "admin_sessions",
        "api_access_tokens",
        "audit_events",
        "booking_day_counts",
        "booking_events",
        "bookings",
        "call_messages",
        "call_status",
        "certificate_checks",
        "closure_notices",
        "closures",
        # what this installation made at a platform, and the prefix it is fixed with: another
        # installation made nothing there, so it starts with neither (ADR 0132 step 2)
        "contact_center_objects",
        "contact_center_provisioning",
        "diagnostic_modes",
        # The platform's own texts are configuration, but the package has no kind for them yet
        # (ADR 0004 step 4c); until then the ``.po`` export is how they move.
        "global_texts",
        # The languages the superuser added carry the same limit: step 4c gives them a kind.
        "languages",
        "instance",
        "integration_reports",
        "alert_deliveries",
        "jobs",
        "reschedule_proposals",
        "change_requests",
        "log_destination_status",
        "mail_domain_checks",  # this host's latest DNS verdicts of its senders (ADR 0073)
        "db_load_hour",  # this host's write-lock measurements (ADR 0036)
        "maintenance_state",
        "overview_layouts",
        "own_certificates",
        "participant_link_bookings",
        "participant_link_sessions",
        "public_address_checks",
        "release_checks",
        "release_listing",
        "report_digest_runs",
        "report_subscriptions",
        "retired_login_suffixes",
        "request_personal_data",
        "running_versions",
        "service_requests",
        "shortfall_acceptances",
        "shortfall_watches",
        "slots",
        "staff",
        "staff_memberships",
        "staff_skills",  # who holds which skill: per person, like ``staff`` (ADR 0121 2b-ii)
        "wallboard_links",
        "staff_refused_entitlements",
        "data_migrations",
        "update_requests",
        "usage_backfill",
        "usage_events",
        "usage_hour",
        "usage_rollup_state",
        "usage_staff_hour",
        "webhook_events",
        "webhook_secret_sightings",  # this host's first sightings of its webhook secrets (ADR 0124)
        "work_items",  # requests and their work: what happened, like bookings (ADR 0121 step 5)
    }
)
"""The tables a document leaves out: bookings and their personal data, the log, staff, and what
belongs to this host. A test fails when a table of the model is in neither set."""
