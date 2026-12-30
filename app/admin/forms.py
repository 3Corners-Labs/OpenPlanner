"""Admin forms: reading submitted values and turning refusals into field messages.

Forms are plain HTML (no JavaScript, CSP without scripts). A ``FormData`` collects the submitted
strings and the parse errors; the domain validates the meaning. Every error is linked to its
input (``aria-describedby``, error summary with anchors) and never repeats the value.

    form = FormData(raw, _)
    minutes = form.integer("slot_minutes")      # None + error when not a whole number
    ... domain call ...  except DomainError as error: form.refusal(error)
"""

import re
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence, Set
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, tzinfo
from urllib.parse import parse_qsl, urlencode

from fastapi import Request
from starlette.responses import RedirectResponse

from app.admin.authz import AccessDenied
from app.admin.connection_inputs import CONNECTION_MESSAGES, CONNECTION_TARGETS
from app.admin.routing_inputs import (
    ROUTING_FIELDS,
    ROUTING_MESSAGE,
    ROUTING_TARGETS,
    TASK_KIND_FIELD,
    TASK_KIND_MESSAGE,
)
from app.domain.contact_center import TASK_KIND, routing_field
from app.domain.errors import DomainError, ErrorCode
from app.domain.theme import TOKENS, TokenKind
from app.i18n import BoundGettext
from app.i18n.dates import format_clock, format_day_compact, local_day
from app.web.errors import FormError
from app.web.locale import RequestLocale
from app.web.protection import RejectedRequest

MAX_FORM_BYTES = 16 * 1024
"""Admin forms are small; anything larger is refused before parsing."""

CLOCK_PATTERN = r"([01]?[0-9]|2[0-3])[:.][0-5][0-9]"
"""A 24-hour time such as ``9:05``, ``09:05`` or ``17.30``; also the inputs' ``pattern``."""

DAY_PATTERN = r"(0?[1-9]|[12][0-9]|3[01])[\-\/.](0?[1-9]|1[0-2])[\-\/.][0-9]{4}"
"""A day-month-year date such as ``03-04-2026``, ``3/4/2026`` or ``3.4.2026``.

Also the inputs' ``pattern``, so ``-`` and ``/`` are escaped for the browser's ``v`` flag.

Times and dates are plain text inputs: a native ``type="time"`` or ``type="date"`` follows the
browser locale (AM/PM, mm/dd/yyyy) whatever the page language, so the admin would see two
formats side by side. ISO ``YYYY-MM-DD`` is still read, for links and older bookmarks.
"""

_CLOCK = re.compile(CLOCK_PATTERN)
_DAY = re.compile(DAY_PATTERN)
_ISO_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

CHANGE_HELD_BACK = "login_first"
"""The ``done`` of a change that waits for a real login (ADR 0162); every page can say it."""

DONE_MESSAGES: dict[str, str] = {
    "created": "admin.done.created",
    "archived": "admin.done.archived",
    "organisation_deleted": "admin.done.organisation_deleted",
    "client_deleted": "admin.done.client_deleted",
    "retried": "admin.done.retried",
    "retry_not_possible": "admin.done.retry_not_possible",
    "diagnostics_on": "admin.done.diagnostics_on",
    "diagnostics_off": "admin.done.diagnostics_off",
    "released": "admin.done.released",
    "completed": "admin.done.work_completed",
    "checked_in": "admin.done.checked_in",
    "saved": "admin.done.saved",
    "zone_changed": "admin.done.zone_changed",
    # ADR 0096: the admin's own overview layout.
    "widget_added": "admin.done.widget_added",
    "widget_moved": "admin.done.widget_moved",
    "widget_removed": "admin.done.widget_removed",
    "layout_reset": "admin.done.layout_reset",
    "unchanged": "admin.done.unchanged",
    "digest_added": "reports.digest.done.added",
    "digest_removed": "reports.digest.done.removed",
    "link_revoked": "reports.display.done.revoked",
    "field_retired": "admin.done.field_retired",
    "added": "admin.done.added",
    "removed": "admin.done.removed",
    "staff_invited": "admin.done.staff_invited",
    "staff_grants_saved": "admin.done.staff_grants_saved",
    "staff_enabled": "admin.done.staff_enabled",
    "staff_disabled": "admin.done.staff_disabled",
    "staff_reset_sent": "admin.done.staff_reset_sent",
    "staff_email_changed": "admin.done.staff_email_changed",
    "staff_unchanged": "admin.done.unchanged",
    "idp_created": "admin.done.idp_created",
    "idp_enabled": "admin.done.idp_enabled",
    "idp_disabled": "admin.done.idp_disabled",
    "idp_key_rotated": "admin.done.idp_key_rotated",
    "webhook_secret_rotated": "admin.done.webhook_secret_rotated",
    "contact_center_paused": "admin.done.contact_center_paused",
    "contact_center_resumed": "admin.done.contact_center_resumed",
    "contact_center_refused": "admin.done.contact_center_refused",
    "contact_center_registered": "admin.done.contact_center_registered",
    "contact_center_saved_not_ready": "admin.done.contact_center_saved_not_ready",
    "contact_center_saved": "admin.done.contact_center_saved",
    "contact_center_not_registered": "admin.done.contact_center_not_registered",
    "contact_center_replaced": "admin.done.contact_center_replaced",
    "contact_center_gone": "admin.done.contact_center_gone",
    "provisioning_prefix_saved": "admin.done.provisioning_prefix_saved",
    "provisioning_prefix_invalid": "admin.done.provisioning_prefix_invalid",
    "provisioning_prefix_taken": "admin.done.provisioning_prefix_taken",
    "provisioning_prefix_fixed": "admin.done.provisioning_prefix_fixed",
    "confirmed_by_staff": "admin.done.confirmed_by_staff",
    "not_pending": "admin.done.not_pending",
    "confirm_lapsed": "admin.done.confirm_lapsed",
    "idp_domain_claimed": "admin.done.idp_domain_claimed",
    "idp_domain_verified": "admin.done.idp_domain_verified",
    "idp_domain_not_found_yet": "admin.done.idp_domain_not_found_yet",
    "logging_created": "admin.done.logging_created",
    "logging_enabled": "admin.done.logging_enabled",
    "logging_disabled": "admin.done.logging_disabled",
    "logo_saved": "admin.done.logo_saved",
    "logo_removed": "admin.done.logo_removed",
    "font_saved": "admin.done.font_saved",
    "font_removed": "admin.done.font_removed",
    "instruction_saved": "admin.done.instruction_saved",
    "instruction_removed": "admin.done.instruction_removed",
    "theme_saved": "admin.done.theme_saved",
    "image_saved": "admin.done.image_saved",
    "image_removed": "admin.done.image_removed",
    "scenario_created": "admin.done.scenario_created",
    "scenario_deleted": "admin.done.scenario_deleted",
    "checked": "admin.done.checked",
    "webex_not_ready": "admin.done.webex_not_ready",
    "webex_refused": "admin.done.webex_refused",
    # ADR 0131 points 7 and 8: the organisation's own webhooks.
    "webex_webhooks_registered": "admin.done.webex_webhooks_registered",
    "webex_webhooks_replaced": "admin.done.webex_webhooks_replaced",
    "webex_webhooks_gone": "admin.done.webex_webhooks_gone",
    "webex_webhooks_not_ready": "admin.done.webex_webhooks_not_ready",
    "webex_webhooks_refused": "admin.done.webex_webhooks_refused",
    "webex_secret_rotated": "admin.done.webex_secret_rotated",
    "webex_secret_rotated_not_registered": "admin.done.webex_secret_rotated_not_registered",
    # ADR 0082 point 9: alert targets, the test alert and the bot token.
    "alert_target_added": "admin.done.alert_target_added",
    "alert_target_removed": "admin.done.alert_target_removed",
    "alert_test_sent": "admin.done.alert_test_sent",
    "alert_test_failed": "admin.done.alert_test_failed",
    "alert_bot_saved": "admin.done.alert_bot_saved",
    "alert_bot_removed": "admin.done.alert_bot_removed",
    "change_waits": "admin.done.change_waits",
    "change_approved": "admin.done.change_approved",
    "change_stopped": "admin.done.change_stopped",
    "alert_refused": "admin.done.alert_refused",
    "fallback_ended": "admin.done.fallback_ended",
    "certificate_uploaded": "admin.done.certificate_uploaded",
    "configuration_applied": "admin.done.configuration_applied",
    "certificate_removed": "admin.done.certificate_removed",
    "certificate_checked": "admin.done.certificate_checked",
    "csr_generated": "admin.done.csr_generated",
    "maintenance_on": "admin.done.maintenance_on",
    "adopted": "admin.done.adopted",
    "login_mapping_saved": "admin.done.login_mapping_saved",
    "login_mapping_refused": "admin.done.login_mapping_refused",
    "maintenance_off": "admin.done.maintenance_off",
    "simulated": "admin.done.simulated",
    "simulated_prepared": "admin.done.simulated_prepared",
    "simulator_no_ids": "admin.done.simulator_no_ids",
    "simulator_no_secret": "admin.done.simulator_no_secret",  # nosec B105 - a catalogue key
    "simulator_refused": "admin.done.simulator_refused",
    "closure_started": "admin.done.closure_started",
    "closure_updated": "admin.done.closure_updated",
    "closure_lifted": "admin.done.closure_lifted",
    "reinstated": "admin.done.reinstated",
    "cancelled": "admin.done.cancelled",
    "cancelled_some": "admin.done.cancelled_some",
    "moved": "admin.done.moved",
    "shortfall_accepted": "admin.done.shortfall_accepted",
    "rebook_requested": "admin.done.rebook_requested",
    "proposed": "admin.done.proposed",
    "proposals_sent": "admin.done.proposals_sent",
    "proposal_withdrawn": "admin.done.proposal_withdrawn",
    "proposal_confirmed_by_staff": "admin.done.proposal_confirmed_by_staff",
    "proposal_gone": "admin.done.proposal_gone",
    "organisation_closed": "admin.done.organisation_closed",
    "organisation_lifted": "admin.done.organisation_lifted",
    "client_enabled": "admin.done.client_enabled",
    "client_disabled": "admin.done.client_disabled",
    "tokens_revoked": "admin.done.tokens_revoked",
    "update_requested": "admin.done.update_requested",
    "channel_saved": "admin.done.channel_saved",
    "check_requested": "admin.done.check_requested",
    "restore_requested": "admin.done.restore_requested",
    "request_cancelled": "admin.done.request_cancelled",
    "texts_saved": "admin.done.texts_saved",
    "texts_imported": "admin.done.texts_imported",
    "language_added": "admin.done.language_added",
    "language_enabled": "admin.done.language_enabled",
    "language_disabled": "admin.done.language_disabled",
    "language_removed": "admin.done.language_removed",
    "test_sent": "admin.done.test_sent",
    "sessions_ended_others": "admin.done.sessions_ended_others",
    "sessions_ended_person": "admin.done.sessions_ended_person",
    "staff_suspended": "admin.done.staff_suspended",
    "staff_reinstated": "admin.done.staff_reinstated",
    "staff_erased": "admin.done.staff_erased",
    # ADR 0121: skills, capacity pools and the skills of a person.
    "skill_created": "admin.done.skill_created",
    "skill_saved": "admin.done.skill_saved",
    "skill_archived": "admin.done.skill_archived",
    "pool_created": "admin.done.pool_created",
    "pool_saved": "admin.done.pool_saved",
    "pool_archived": "admin.done.pool_archived",
    "staff_skills_saved": "admin.done.staff_skills_saved",
    "staff_screen_name_saved": "admin.done.staff_screen_name_saved",
    "staff_screen_name_cleared": "admin.done.staff_screen_name_cleared",
    "staff_screen_name_unchanged": "admin.done.staff_screen_name_unchanged",
    # ADR 0121 step 2d: the flows of a service.
    "flow_created": "admin.done.flow_created",
    "flow_saved": "admin.done.flow_saved",
    "flow_saved_adjusted": "admin.done.flow_saved_adjusted",
    "flow_subject_saved": "admin.done.flow_subject_saved",
    "flow_prepared": "admin.done.flow_prepared",
    "flow_published": "admin.done.flow_published",
    "flow_discarded": "admin.done.flow_discarded",
    "flow_deleted": "admin.done.flow_deleted",
    "flow_activated": "admin.done.flow_activated",
    "flow_archived": "admin.done.flow_archived",
}
"""Confirmations after a change; only these keys are read from ``?done=``."""

FIELD_MESSAGES: dict[str, str] = {
    # ADR 0083 point 10: the domain claimed for an identity provider.
    "domain": "admin.form.error.idp_domain_invalid",
    # ADR 0106 point 6: the user name typed on the staff invitation.
    "user_name": "admin.form.error.staff_user_name_invalid",
    # ADR 0095: the address typed on the staff invitation and when changing a person's address.
    "email": "admin.staff.invite.error.email",
    # ADR 0084 point 5: the name typed back on a confirmation page.
    "confirmation": "admin.form.error.confirmation_mismatch",
    "name": "admin.form.error.name",
    "slug": "admin.form.error.slug",
    "idp_key": "admin.form.error.idp_key",
    "organisation": "admin.form.error.organisation",
    "default_locale": "admin.form.error.default_locale",
    "timezone": "admin.form.error.timezone",
    # ADR 0121 step 7: a pool's waiting limit, a whole number from 1 to 1000 or empty.
    "max_waiting": "admin.form.error.max_waiting",
    "slot_minutes": "admin.form.error.slot_minutes",
    "min_notice_minutes": "admin.form.error.min_notice_minutes",
    "horizon_days": "admin.form.error.horizon_days",
    "dispatch_lead_minutes": "admin.form.error.dispatch_lead_minutes",
    "dispatch_kind": "admin.form.error.choice",
    "participant_change_lead_minutes": "admin.form.error.participant_change_lead_minutes",
    "planner_change_min_lead_minutes": "admin.form.error.planner_change_min_lead_minutes",
    "queue_visible_from_minutes": "admin.form.error.queue_visible_from_minutes",
    "queue_free_pick_allowed": "admin.form.error.choice",
    "max_bookings_per_email": "admin.form.error.max_bookings_per_email",
    "reschedule_auto_send": "admin.form.error.choice",
    "reschedule_auto_delay_minutes": "admin.form.error.reschedule_auto_delay_minutes",
    "reschedule_auto_max_bookings": "admin.form.error.reschedule_auto_max_bookings",
    "calendar_invite_address": "admin.form.error.calendar_invite_address",
    "fallback_space_room_id": "admin.form.error.fallback_space_room_id",
    "phone_mode": "admin.form.error.phone_mode",
    "video_host_email": "admin.form.error.video_host_email",
    **dict.fromkeys(ROUTING_FIELDS, ROUTING_MESSAGE),
    # ADR 0032: the routing's own refusals, linked to the settings form's inputs (FIELD_TARGET).
    **dict.fromkeys(ROUTING_TARGETS, ROUTING_MESSAGE),
    # ADR 0123 step 7a: a task kind that is not offered, from the form or from the domain.
    routing_field(TASK_KIND): TASK_KIND_MESSAGE,
    TASK_KIND_FIELD: TASK_KIND_MESSAGE,
    **CONNECTION_MESSAGES,
    "offer": "admin.form.error.choice",
    "embedding_enabled": "admin.form.error.choice",
    "trial_call_enabled": "admin.form.error.choice",
    "join_client": "admin.form.error.choice",
    "embedded_call_webex_option": "admin.form.error.choice",
    "trial_call_minutes": "admin.form.error.trial_call_minutes",
    "trial_calls_per_booking": "admin.form.error.trial_calls_per_booking",
    "not_picked_up_minutes": "admin.form.error.not_picked_up_minutes",
    "direct_call_max_concurrent": "admin.form.error.direct_call_max_concurrent",
    "display_name": "admin.form.error.display_name",
    "accent_color": "admin.form.error.accent_color",
    "logo": "admin.form.error.logo",
    "header_style": "admin.form.error.choice",
    **{
        spec.field: "admin.form.error.contrast"
        if spec.kind is TokenKind.COLOUR
        else "admin.form.error.token_range"
        for spec in TOKENS
    },
    "weekday": "admin.form.error.weekday",
    "opens": "admin.form.error.time",
    "closes": "admin.form.error.time",
    "window": "admin.form.error.window",
    "capacity": "admin.form.error.capacity",
    "label": "admin.form.error.label",
    "split_at": "admin.form.error.split_at",
    "valid_from": "admin.form.error.date",
    "valid_to": "admin.form.error.valid_to",
    "day": "admin.form.error.day",
    "schedule_rules": "admin.form.error.overlap",
    "schedule_overrides": "admin.form.error.override_conflict",
    "holiday_day": "admin.form.error.holiday_day",
    "year": "admin.form.error.year",
    "calendars": "admin.form.error.calendars",
    "source": "admin.form.error.choice",
    "starts_at": "admin.form.error.moment",
    "ends_at": "admin.form.error.ends_at",
    "expected_end": "admin.form.error.expected_end",
    "notice_nl": "admin.form.error.notice",
    "notice_en": "admin.form.error.notice",
    "heading_nl": "admin.form.error.closure_heading",
    "heading_en": "admin.form.error.closure_heading",
    "scenario_name": "admin.form.error.scenario_name",
    "alt_nl": "admin.form.error.image_alt",
    "alt_en": "admin.form.error.image_alt",
    "start": "admin.form.error.start",
    "scopes": "admin.form.error.scopes",
    "groups": "admin.form.error.groups",
    "networks": "admin.form.error.networks",
    "lifetime_days": "admin.form.error.lifetime_days",
    "smtp_host": "admin.form.error.smtp_host",
    "smtp_port": "admin.form.error.smtp_port",
    "smtp_security": "admin.form.error.smtp_security",
    "smtp_username": "admin.form.error.integration_text",
    "smtp_credential": "admin.form.error.smtp_credential",
    "smtp_credential_missing": "admin.form.error.smtp_credential_missing",
    "sender_address": "admin.form.error.sender_address",
    "sender_name": "admin.form.error.sender_name",
    "reply_to_address": "admin.form.error.reply_to_address",
    "dkim_selector": "admin.form.error.dkim_selector",
    "sms_provider": "admin.form.error.sms_provider",
    "sms_api_base_url": "admin.form.error.sms_api_base_url",
    "sms_api_key": "admin.form.error.sms_api_key",
    "sms_api_key_missing": "admin.form.error.sms_api_key_missing",
    "sms_sender_id": "admin.form.error.sms_sender_id",
    "sms_country_code": "admin.form.error.sms_country_code",
    "test_recipient": "admin.form.error.test_recipient",
    "channel": "admin.form.error.reminder_channel",
    "minutes_before": "admin.form.error.reminder_offset",
    "reminders": "admin.form.error.reminder_limit",
    "name_nl": "admin.form.error.role_name",
    "name_en": "admin.form.error.role_name",
    "claim_value": "admin.form.error.claim_value",
    "permissions": "admin.form.error.permissions",
    "template": "admin.form.error.choice",
    "key": "admin.form.error.idp_key",
    "discovery_url": "admin.form.error.discovery_url",
    "client_id": "admin.form.error.integration_text",
    "client_auth": "admin.form.error.choice",
    "client_secret": "admin.form.error.client_secret",  # noqa: S105  # nosec B105 - a key
    "entitlement_claim": "admin.form.error.entitlement_claim",
    "entitlement_prefix": "admin.form.error.entitlement_prefix",
    "mfa_policy": "admin.form.error.choice",
    "mfa_amr_values": "admin.form.error.mfa_values",
    "mfa_acr_values": "admin.form.error.mfa_values",
    # ADR 0121: the code and labels of a skill, the name of a capacity pool.
    "skill_code": "admin.form.error.skill_code",
    "skill_label": "admin.form.error.skill_label",
    "pool_name": "admin.form.error.pool_name",
    "pool_code": "admin.form.error.pool_code",
    # ADR 0121 step 2d: the code, the name, the length and the choices of a flow.
    "flow_code": "admin.form.error.flow_code",
    "labels": "admin.form.error.flow_labels",
    "duration_minutes": "admin.form.error.slot_minutes",
    "interaction_kind": "admin.form.error.choice",
    "handling_action": "admin.form.error.choice",
    "dispatch": "admin.form.error.choice",
    "completion": "admin.form.error.choice",
    "capacity_pool_id": "admin.form.error.flow_choice",
    "required_skill_ids": "admin.form.error.flow_choice",
    "subject_skill_ids": "admin.form.error.flow_choice",
    "default_for": "admin.form.error.flow_default_for",
}
"""Message per field for ``invalid_configuration``; the key is also the input's id."""

FIELD_TARGET: dict[str, str] = {
    "window": "closes",
    "schedule_rules": "opens",
    "schedule_overrides": "day",
    "skill_label": "label_nl",
    "labels": "label_nl",
    "default_for": "default_appointment",
    "required_skill_ids": "required_skills",
    "subject_skill_ids": "subjects",
    **ROUTING_TARGETS,
    **CONNECTION_TARGETS,
    "smtp_credential_missing": "smtp_credential",
    "sms_api_key_missing": "sms_api_key",
}
"""Schedule-level refusals are linked to the input the admin most likely needs to change."""

CODE_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.CONFIGURATION_PASSPHRASE_SHORT: "admin.form.error.configuration_passphrase_short",
    ErrorCode.CONFIGURATION_PASSPHRASE_WRONG: "admin.form.error.configuration_passphrase_wrong",
    ErrorCode.CONFIGURATION_PLAINTEXT_DISABLED: "admin.form.error.configuration_plaintext_disabled",
    ErrorCode.CONFIGURATION_PLAINTEXT_UNCONFIRMED: (
        "admin.form.error.configuration_plaintext_unconfirmed"
    ),
    ErrorCode.CONFIGURATION_PACKAGE_INVALID: "admin.form.error.configuration_package_invalid",
    ErrorCode.CONFIGURATION_PACKAGE_TOO_LARGE: "admin.form.error.configuration_package_too_large",
    ErrorCode.CONFIGURATION_REVISION_PUBLISHED: (
        "admin.form.error.configuration_revision_published"
    ),
    ErrorCode.CONFIGURATION_DRAFT_FLOW_IN_USE: "admin.form.error.configuration_draft_flow_in_use",
    ErrorCode.CONFIGURATION_POOL_WITHOUT_CODE: "admin.form.error.configuration_pool_without_code",
    ErrorCode.CONFIGURATION_TOO_MANY_CHANGES: "admin.form.error.configuration_too_many_changes",
    ErrorCode.SLUG_TAKEN: "admin.form.error.slug_taken",
    ErrorCode.SCENARIO_NAME_TAKEN: "admin.form.error.scenario_name_taken",
    ErrorCode.ALERT_TARGET_TAKEN: "admin.form.error.alert_target_taken",
    ErrorCode.GROUP_ARCHIVED: "admin.form.error.group_archived",
    ErrorCode.CONFIRMATION_MISMATCH: "admin.form.error.confirmation_mismatch",
    ErrorCode.API_CLIENT_ENABLED: "admin.form.error.api_client_enabled",
    ErrorCode.API_CLIENT_HOST_MANAGED: "admin.form.error.api_client_host_managed",
    ErrorCode.ORGANISATION_IN_USE: "admin.form.error.organisation_in_use",
    ErrorCode.ORGANISATION_HAS_GROUPS: "admin.form.error.organisation_has_groups",
    ErrorCode.ORGANISATION_HAS_API_CLIENTS: "admin.form.error.organisation_has_api_clients",
    ErrorCode.IDP_KEY_TAKEN: "admin.form.error.idp_key_taken",
    ErrorCode.STAFF_DIRECTORY_UNAVAILABLE: "admin.form.error.staff_directory_unavailable",
    ErrorCode.STAFF_ADDRESS_IN_USE: "admin.form.error.staff_address_in_use",
    ErrorCode.IDP_DOMAIN_INVALID: "admin.form.error.idp_domain_invalid",
    ErrorCode.IDP_DOMAIN_RESERVED: "admin.form.error.idp_domain_reserved",
    ErrorCode.IDP_DOMAIN_TAKEN: "admin.form.error.idp_domain_taken",
    ErrorCode.IDP_DOMAIN_LIMIT: "admin.form.error.idp_domain_limit",
    ErrorCode.IDP_DOMAIN_NOT_FOUND: "admin.form.error.idp_domain_not_found",
    ErrorCode.STAFF_USER_NAME_INVALID: "admin.form.error.staff_user_name_invalid",
    ErrorCode.STAFF_USER_NAME_IN_USE: "admin.form.error.staff_user_name_in_use",
    ErrorCode.STAFF_GRANT_REFUSED: "admin.form.error.staff_grant_refused",
    ErrorCode.STAFF_NOT_FOUND: "admin.form.error.staff_not_found",
    ErrorCode.STAFF_MAIL_FAILED: "admin.form.error.staff_mail_failed",
    ErrorCode.IDENTITY_PROVIDER_LIMIT_REACHED: "admin.form.error.identity_provider_limit",
    ErrorCode.ISSUER_TAKEN: "admin.form.error.issuer_taken",
    ErrorCode.DISCOVERY_REFUSED: "admin.form.error.discovery_refused",
    ErrorCode.ORGANISATION_NOT_FOUND: "admin.form.error.organisation",
    ErrorCode.GROUP_HAS_FUTURE_BOOKINGS: "admin.form.error.future_bookings",
    ErrorCode.CONTACT_CENTER_UNAVAILABLE: "admin.form.error.contact_center_unavailable",
    ErrorCode.OWN_QUEUE_IN_USE: "admin.form.error.own_queue_in_use",
    ErrorCode.DATABASE_BUSY: "error.database_busy",
    ErrorCode.HOLIDAY_CALENDAR_IN_USE: "admin.form.error.calendar_in_use",
    ErrorCode.CLOSURE_EXISTS: "admin.form.error.closure_exists",
    ErrorCode.CLOSURE_NOT_FOUND: "admin.form.error.closure_not_found",
    ErrorCode.SCENARIO_NOT_FOUND: "admin.form.error.scenario_not_found",
    ErrorCode.BOOKING_NOT_ACTIVE: "error.booking_not_active",
    ErrorCode.BOOKING_NOT_PENDING: "error.booking_not_pending",
    ErrorCode.BOOKING_LOCKED: "error.booking_locked",
    ErrorCode.GROUP_CLOSED: "error.group_closed",
    ErrorCode.SLOT_FULL: "error.slot_full",
    ErrorCode.BOOKING_LIMIT_REACHED: "admin.form.error.booking_limit_reached",
    ErrorCode.SLOT_UNAVAILABLE: "error.slot_unavailable",
    ErrorCode.OUTSIDE_BOOKING_WINDOW: "error.outside_booking_window",
    ErrorCode.SAME_SLOT: "error.same_slot",
    ErrorCode.PLANNER_TOO_LATE: "admin.form.error.planner_too_late",
    ErrorCode.MOVE_CAUSES_SHORTFALL: "admin.form.error.move_causes_shortfall",
    ErrorCode.SLOT_CHANGED: "admin.form.error.slot_changed",
    ErrorCode.REMINDER_EXISTS: "admin.form.error.reminder_exists",
    ErrorCode.INTEGRATION_NOT_READY: "admin.form.error.settings_key",
    ErrorCode.ROLE_CHANGED: "admin.form.error.role_changed",
    ErrorCode.POOL_STAFFING_CHANGED: "admin.pool_staffing.error.changed",
    ErrorCode.MAINTENANCE_FROM_ENVIRONMENT: "admin.form.error.maintenance_from_environment",
    ErrorCode.SETTING_NOT_EDITABLE: "admin.form.error.setting_not_editable",
    ErrorCode.SETTING_LOCKED: "admin.form.error.setting_locked",
    ErrorCode.SETTING_INVALID: "admin.form.error.setting_invalid",
    ErrorCode.SETTING_COMBINATION: "admin.form.error.setting_combination",
    ErrorCode.SETTING_EXPIRY: "admin.form.error.setting_expiry",
    ErrorCode.SETTING_NO_KEY: "admin.form.error.setting_no_key",
    ErrorCode.APPROVAL_REQUIRED: "admin.form.error.approval_required",
    ErrorCode.APPROVAL_NOT_OFF: "admin.form.error.approval_not_off",
    ErrorCode.APPROVAL_NEEDS_SECOND: "admin.form.error.approval_needs_second",
    ErrorCode.APPROVAL_NEEDS_RECIPIENT: "admin.form.error.approval_needs_recipient",
    ErrorCode.APPROVAL_SAME_PERSON: "admin.form.error.approval_same_person",
    ErrorCode.HELD_CHANGE_GONE: "admin.form.error.held_change_gone",
    ErrorCode.HELD_CHANGE_NOT_YOURS: "admin.form.error.held_change_not_yours",
    ErrorCode.LOG_DESTINATION_NAME_TAKEN: "admin.form.error.log_destination_name_taken",
    ErrorCode.HELD_CHANGE_STALE: "admin.form.error.held_change_stale",
    ErrorCode.HELD_CHANGE_LIMIT: "admin.form.error.held_change_limit",
    ErrorCode.HELD_CHANGE_WAITS: "admin.form.error.held_change_waits",
    ErrorCode.SETTING_NOT_LOCKED: "admin.form.error.setting_not_locked",
    ErrorCode.TLS_CERTIFICATE_UNREADABLE: "admin.form.error.tls_certificate_unreadable",
    ErrorCode.TLS_KEY_MISMATCH: "admin.form.error.tls_key_mismatch",
    ErrorCode.TLS_NAME_MISMATCH: "admin.form.error.tls_name_mismatch",
    ErrorCode.TLS_CERTIFICATE_EXPIRED: "admin.form.error.tls_certificate_expired",
    ErrorCode.TLS_CERTIFICATE_NOT_YET_VALID: "admin.form.error.tls_certificate_not_yet_valid",
    ErrorCode.TLS_CERTIFICATE_MISSING: "admin.form.error.tls_certificate_missing",
    ErrorCode.TLS_CERTIFICATE_IN_USE: "admin.form.error.tls_certificate_in_use",
    ErrorCode.TLS_SOURCE_NOT_APPLICABLE: "admin.form.error.tls_source_not_applicable",
    ErrorCode.TLS_KEY_MISSING: "admin.form.error.tls_key_missing",
    ErrorCode.TLS_VOLUME_UNWRITABLE: "admin.form.error.tls_volume_unwritable",
    ErrorCode.PROXY_NOT_REPORTING: "admin.form.error.proxy_not_reporting",
    ErrorCode.LOGIN_LOCKOUT: "admin.form.error.login_lockout",
}


COMBINATION_MESSAGES: dict[str, str] = {
    "embedded_call_enabled": "admin.form.error.embedded_call_production_hold",
}
"""A refused combination that has its own words, by the key that was saved (ADR 0123 point 18)."""


def refusal_message(key: str, error: DomainError) -> str:
    """Return the message key for a refused change of ``key``, shown at its row.

    A combination the rules refuse names its own rule where it has one, so the superuser reads
    what to do instead of the general sentence.
    """
    if error.code is ErrorCode.SETTING_COMBINATION and key in COMBINATION_MESSAGES:
        return COMBINATION_MESSAGES[key]
    return CODE_MESSAGES.get(error.code, "error.invalid_request")


@dataclass(frozen=True)
class Option:
    """One choice of a select or radio group."""

    value: str
    label: str


def options(pairs: Iterable[tuple[str, str]]) -> tuple[Option, ...]:
    """Return select options from ``(value, label)`` pairs."""
    return tuple(Option(value, label) for value, label in pairs)


def moment_label(at: datetime, tz: tzinfo, locale: str) -> str:
    """Return a compact local date and time: ``5 jan 2026, 09:00``."""
    return f"{format_day_compact(local_day(at, tz), locale)}, {format_clock(at, tz, locale)}"


def slot_options(starts: Sequence[datetime], tz: tzinfo, locale: str) -> tuple[Option, ...]:
    """Return free start times as select options: the ISO value and ``5 jan 2026, 09:00``."""
    return tuple(Option(start.isoformat(), moment_label(start, tz, locale)) for start in starts)


@dataclass(frozen=True)
class Field:
    """Everything a template needs to render one labelled input accessibly.

    Attributes:
        name: Input name and id.
        label: Visible label.
        kind: ``text``, ``number``, ``time`` (24-hour text), ``date`` (dd-mm-yyyy text),
            ``datetime`` (a date input plus a 24-hour ``{name}_time`` input; value
            ``YYYY-MM-DDTHH:MM``), ``textarea``, ``select`` or ``secret`` (a write-only
            password input that shows whether one is stored, ADR 0135).
        value: Current or submitted value.
        hint: Help text, linked with ``aria-describedby``.
        error: Message for this field, linked the same way.
        options: Choices of a select.
        required: Whether the input is required.
        readonly: Shown but not editable (for example the slug).
        attributes: Extra input attributes such as ``min`` and ``step``.
        more: The input's section of the manual (rendered HTML), shown in an (i) disclosure
            (ADR 0033).
        more_link: The help page anchored at that section.
        secret_set: For ``kind="secret"``: whether a secret is stored (ADR 0135 point 1).
    """

    name: str
    label: str
    kind: str = "text"
    value: str = ""
    hint: str | None = None
    error: str | None = None
    options: tuple[Option, ...] = ()
    required: bool = True
    readonly: bool = False
    attributes: Mapping[str, str] = field(default_factory=dict)
    more: str | None = None
    more_link: str | None = None
    secret_set: bool = False

    @property
    def described_by(self) -> str:
        """Return the ids of hint and error, for ``aria-describedby``."""
        ids = [f"{self.name}-hint" if self.hint else "", f"{self.name}-error" if self.error else ""]
        return " ".join(i for i in ids if i)

    @property
    def clock_pattern(self) -> str:
        """Return the ``pattern`` of a 24-hour time input (``CLOCK_PATTERN``)."""
        return CLOCK_PATTERN

    @property
    def day_pattern(self) -> str:
        """Return the ``pattern`` of a date input (``DAY_PATTERN``)."""
        return DAY_PATTERN

    @property
    def date_text(self) -> str:
        """Return the value of a ``date`` field as dd-mm-yyyy; typed text is kept as is."""
        return _day_text(self.value)

    @property
    def moment_parts(self) -> tuple[str, str]:
        """Return the date (dd-mm-yyyy) and time of a ``datetime`` field."""
        day, _, clock = self.value.partition("T")
        return _day_text(day), clock


class FormData:
    """Submitted form values with parse errors collected per field.

    Every value is trimmed of surrounding white space, except through ``secret``: a password
    or key belongs to another system and is kept exactly as typed (ADR 0008).

    Args:
        values: The submitted strings, as the browser sent them.
        gettext: Translates error messages.
    """

    def __init__(self, values: Mapping[str, str], gettext: BoundGettext) -> None:
        """Keep the trimmed values and, for ``secret``, the untouched ones; no error yet."""
        self.values = {key: value.strip() for key, value in values.items()}
        self._raw = dict(values)
        self.errors: list[FormError] = []
        self._ = gettext

    def text(self, name: str) -> str:
        """Return the submitted text of ``name`` ('' when absent)."""
        return self.values.get(name, "")

    def secret(self, name: str) -> str | None:
        """Return the write-only secret ``name`` exactly as typed, spaces included.

        A provider may issue a password that starts or ends with a space; trimming it would
        store another password and break the login later. ``None`` when the input is absent,
        empty or only white space: the admin typed no new secret and the stored one is kept.
        The domain decides whether the secret's shape is acceptable.
        """
        raw = self._raw.get(name, "")
        return raw if raw.strip() else None

    def value(self, name: str, *, secret: bool) -> str | None:
        """Return ``secret(name)`` for a write-only input, else ``text(name)``."""
        return self.secret(name) if secret else self.text(name)

    def optional_text(self, name: str) -> str | None:
        """Return the submitted text, or ``None`` when empty."""
        return self.text(name) or None

    def integer(self, name: str) -> int | None:
        """Return a whole number, or ``None`` with an error for ``name``."""
        raw = self.text(name)
        if raw.isascii() and raw.isdigit() and len(raw) <= 6:
            return int(raw)
        self._fail(name)
        return None

    def optional_integer(self, name: str) -> int | None:
        """Return a whole number, or ``None`` when empty (an error when not a number)."""
        return self.integer(name) if self.text(name) else None

    def clock(self, name: str) -> time | None:
        """Return a 24-hour time of day (see ``CLOCK_PATTERN``), or ``None`` with an error."""
        parsed = _parse_clock(self.text(name))
        if parsed is None:
            self._fail(name, "admin.form.error.time")
        return parsed

    def day(self, name: str) -> date | None:
        """Return a date (see ``DAY_PATTERN``), or ``None`` with an error."""
        parsed = _parse_day(self.text(name))
        if parsed is None:
            self._fail(name, "admin.form.error.date")
        return parsed

    def optional_day(self, name: str) -> date | None:
        """Return a date, ``None`` when empty, or ``None`` with an error when malformed."""
        return self.day(name) if self.text(name) else None

    def optional_moment(self, name: str, tz: tzinfo) -> datetime | None:
        """Return the ``datetime`` field ``name`` in ``tz`` as UTC; ``None`` if empty or malformed.

        The day comes from ``name`` and the time from ``{name}_time``; both or neither. Parsing
        happens here, at the edge, so the domain only sees UTC (CLAUDE.md).
        """
        raw_day, raw_clock = self.text(name), self.text(f"{name}_time")
        if not raw_day and not raw_clock:
            return None
        day, clock = _parse_day(raw_day), _parse_clock(raw_clock)
        if day is None or clock is None:
            self._fail(name, "admin.form.error.moment")
            return None
        try:
            return datetime.combine(day, clock, tz).astimezone(UTC)
        except OverflowError:  # year 1 or 9999 beyond UTC: no moment this service can hold
            self._fail(name, "admin.form.error.moment")
            return None

    def moment_value(self, name: str, default: str = "") -> str:
        """Return a submitted ``datetime`` field as ``dayTtime`` to re-render, or ``default``."""
        if name not in self.values and f"{name}_time" not in self.values:
            return default
        return f"{self.text(name)}T{self.text(f'{name}_time')}"

    def checked(self, name: str) -> bool:
        """Return whether the checkbox ``name`` was ticked."""
        return self.text(name) == "yes"

    def choice(self, name: str, allowed: Set[str]) -> str | None:
        """Return the submitted value if it is one of ``allowed``; else ``None`` with an error."""
        value = self.text(name)
        if value in allowed:
            return value
        self._fail(name)
        return None

    def refusal(self, error: DomainError) -> None:
        """Add the message for a domain refusal, linked to its field where it has one."""
        if error.code is ErrorCode.INVALID_CONFIGURATION and error.field in FIELD_MESSAGES:
            linked = FIELD_TARGET.get(error.field, error.field)
            self.errors.append(FormError(linked, self._(FIELD_MESSAGES[error.field])))
            return
        target = error.field if error.field in FIELD_MESSAGES else None
        if error.code is ErrorCode.ORGANISATION_NOT_FOUND:
            target = "organisation"
        message = CODE_MESSAGES.get(error.code, "error.invalid_request")
        self.errors.append(FormError(target, self._(message)))

    def reject(self, name: str, key: str) -> None:
        """Link the sentence of catalogue key ``key`` to the field ``name`` (a rule of its own)."""
        self._fail(name, key)

    def error_for(self, name: str) -> str | None:
        """Return the first message linked to ``name``."""
        return next((e.message for e in self.errors if e.field == name), None)

    def _fail(self, name: str, key: str | None = None) -> None:
        """Record that ``name`` could not be read, with ``key`` or the field's own message."""
        message = key or FIELD_MESSAGES.get(name, "error.invalid_request")
        self.errors.append(FormError(name, self._(message)))


def _parse_clock(raw: str) -> time | None:
    """Return the 24-hour time in ``raw``, or ``None`` when it is not one."""
    if not _CLOCK.fullmatch(raw):
        return None
    hours, minutes = re.split(r"[:.]", raw)
    return time(int(hours), int(minutes))


def _parse_day(raw: str) -> date | None:
    """Return the date in ``raw`` (day-month-year or ISO), or ``None`` when it is not one."""
    if _ISO_DAY.fullmatch(raw):
        parts = raw.split("-")
    elif _DAY.fullmatch(raw):
        parts = re.split(r"[-/.]", raw)[::-1]
    else:
        return None
    year, month, day = (int(part) for part in parts)
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _day_text(value: str) -> str:
    """Return an ISO date as dd-mm-yyyy for an input; anything else unchanged."""
    if not _ISO_DAY.fullmatch(value):
        return value
    year, month, day = value.split("-")
    return f"{day}-{month}-{year}"


def done_message(
    request: Request, _: BoundGettext, only: Collection[str] | None = None
) -> str | None:
    """Return the confirmation named by ``?done=``, if it is a known one.

    ``?count=`` (digits only) fills a ``{count}`` in the confirmation, e.g. how many
    bookings an emergency closure suspended. ``only`` limits it to those keys, for a page whose
    sections each show their own confirmation.
    """
    key = request.query_params.get("done", "")
    raw = request.query_params.get("count", "")
    count = int(raw) if raw.isdigit() and len(raw) <= 6 else 0
    known = key in DONE_MESSAGES and (only is None or key in only)
    return _(DONE_MESSAGES[key], count=count) if known else None


def redirect_done(
    url: str, done: str, count: int | None = None, *, anchor: str = ""
) -> RedirectResponse:
    """Answer a successful change with a redirect to ``url`` and its confirmation.

    ``url`` may carry a query of its own (``?year=2027``); ``done`` (and ``count``, for
    confirmations that state a number) are appended to it. ``anchor`` scrolls the page to
    the part the confirmation is about.
    """
    separator = "&" if "?" in url else "?"
    suffix = f"&count={count}" if count is not None else ""
    fragment = f"#{anchor}" if anchor else ""
    return RedirectResponse(f"{url}{separator}done={done}{suffix}{fragment}", status_code=303)


def refused_message(request: Request, texts: Mapping[str, str], _: BoundGettext) -> str | None:
    """Return why the page's action was refused, named by ``?refused=``, if ``texts`` knows it.

    The counterpart of ``done_message`` for a refusal that sends the admin back to the page
    (``redirect_refused``), such as an export over a limit. ``texts`` is the page's closed list
    of codes and catalogue keys; any other value shows nothing and is never echoed.
    """
    code = request.query_params.get("refused", "")
    return _(texts[code]) if code in texts else None


def redirect_refused(url: str, code: str) -> RedirectResponse:
    """Answer a refused action with a redirect to the page ``url`` and the reason ``code``.

    Post/redirect/get, as ``redirect_done``: the page shows the reason (``refused_message``),
    and nothing at the action's own address does, so a reload, a link or a login there cannot
    run the action again. ``url`` may carry a query of its own; ``code`` is a code of the
    page's closed list.
    """
    separator = "&" if "?" in url else "?"
    return RedirectResponse(f"{url}{separator}{urlencode({'refused': code})}", status_code=303)


INBOUND_STATES = {"on": True, "off": False}
"""The state a button of a pause form asks for, by its value (ADR 0124 point 9)."""


async def wanted_inbound(request: Request, locale: RequestLocale) -> bool:
    """Return the state a pause form's button asks for: the state, never a toggle.

    So a stale page that presses the same button twice does the same thing twice.

    Raises:
        RejectedRequest: 422 for any other value.
    """
    wanted = (await read_form(request, locale)).values.get("inbound")
    if wanted not in INBOUND_STATES:
        raise RejectedRequest(422)
    return INBOUND_STATES[wanted]


async def read_form(request: Request, locale: RequestLocale) -> FormData:
    """Read a urlencoded form body (only the first value of every name).

    Raises:
        RejectedRequest: 413 for bodies above ``MAX_FORM_BYTES``.
    """
    raw = await request.body()
    if len(raw) > MAX_FORM_BYTES:
        raise RejectedRequest(413)
    body = raw.decode("utf-8", errors="replace")
    values: dict[str, str] = {}
    for key, value in parse_qsl(body, keep_blank_values=True):
        values.setdefault(key, value)
    return FormData(values, locale.gettext)


_noted: ContextVar[list[DomainError] | None] = ContextVar("noted_refusals", default=None)


@contextmanager
def noted_refusals() -> Iterator[list[DomainError]]:
    """Collect every refusal a route handles in the block, for a page that is not that route's."""
    found: list[DomainError] = []
    token = _noted.set(found)
    try:
        yield found
    finally:
        _noted.reset(token)


def note_refusal(error: DomainError) -> None:
    """Tell the page around this route, if there is one, that nothing was made and why."""
    if (noted := _noted.get()) is not None:
        noted.append(error)


def raise_refusal(error: DomainError) -> None:
    """Turn refusals that are not form errors into the portal's responses.

    Raises:
        AccessDenied: For ``not_permitted`` (the domain re-checked the matrix).
    """
    note_refusal(error)
    if error.code is ErrorCode.NOT_PERMITTED:
        raise AccessDenied from error
