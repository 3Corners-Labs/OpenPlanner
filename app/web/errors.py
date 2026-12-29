"""Turn domain error codes into HTTP statuses and translated messages.

The domain only knows codes (``DomainError``); this module is the one place that maps them
to text. Messages never contain submitted values, so no personal data is echoed back.
"""

from dataclasses import dataclass

from app.domain.errors import DomainError, ErrorCode
from app.i18n import BoundGettext

ERROR_KEYS: dict[ErrorCode, str] = {
    ErrorCode.SLOT_FULL: "error.slot_full",
    ErrorCode.BOOKING_LIMIT_REACHED: "error.booking_limit_reached",
    ErrorCode.SLOT_UNAVAILABLE: "error.slot_unavailable",
    # ADR 0023 step 2: the machine API answers these as codes; the texts are for completeness.
    ErrorCode.CHANGE_REQUESTS_DISABLED: "error.change_requests_disabled",
    ErrorCode.INVALID_APPOINTMENT_CODE: "error.invalid_appointment_code",
    ErrorCode.CHANGE_REQUEST_NOT_FOUND: "error.change_request_not_found",
    # ADR 0138 point 6: a refused row of another organisation reads as a missing one.
    ErrorCode.TENANT_BOUNDARY: "error.not_found.text",
    ErrorCode.OUTSIDE_BOOKING_WINDOW: "error.outside_booking_window",
    ErrorCode.BOOKING_LOCKED: "error.booking_locked",
    ErrorCode.PROPOSAL_NOT_OPEN: "error.proposal_not_open",
    ErrorCode.BOOKING_NOT_ACTIVE: "error.booking_not_active",
    ErrorCode.BOOKING_NOT_PENDING: "error.booking_not_pending",
    ErrorCode.SAME_SLOT: "error.same_slot",
    ErrorCode.DATABASE_BUSY: "error.database_busy",
    ErrorCode.INVALID_CONTACT: "error.invalid_request",
    ErrorCode.INVALID_RANGE: "error.invalid_request",
    ErrorCode.INVALID_CONFIGURATION: "error.invalid_request",
    ErrorCode.FLOW_NOT_AVAILABLE: "error.invalid_request",
    ErrorCode.FLOW_DEFAULT_AMBIGUOUS: "error.invalid_request",  # a server fault, like the above
    ErrorCode.GROUP_NOT_FOUND: "error.not_found.text",
    ErrorCode.BOOKING_NOT_FOUND: "error.not_found.text",
    ErrorCode.LINK_REQUIRED: "error.link_required",
    ErrorCode.SCHEDULE_ITEM_NOT_FOUND: "error.not_found.text",
    ErrorCode.ORGANISATION_NOT_FOUND: "error.not_found.text",
    ErrorCode.NOT_PERMITTED: "admin.forbidden.text",
    ErrorCode.SLUG_TAKEN: "admin.form.error.slug_taken",
    ErrorCode.GROUP_HAS_FUTURE_BOOKINGS: "admin.form.error.future_bookings",
    ErrorCode.OWN_QUEUE_IN_USE: "admin.form.error.own_queue_in_use",
    ErrorCode.CONTACT_CENTER_UNAVAILABLE: "admin.form.error.contact_center_unavailable",
    ErrorCode.GROUP_ARCHIVED: "admin.form.error.group_archived",
    ErrorCode.CONFIRMATION_MISMATCH: "admin.form.error.confirmation_mismatch",
    ErrorCode.API_CLIENT_ENABLED: "admin.form.error.api_client_enabled",
    ErrorCode.API_CLIENT_HOST_MANAGED: "admin.form.error.api_client_host_managed",
    ErrorCode.ORGANISATION_IN_USE: "admin.form.error.organisation_in_use",
    ErrorCode.ORGANISATION_HAS_GROUPS: "admin.form.error.organisation_has_groups",
    ErrorCode.ORGANISATION_HAS_API_CLIENTS: "admin.form.error.organisation_has_api_clients",
    ErrorCode.INTEGRATION_NOT_READY: "error.invalid_request",
    ErrorCode.DIRECT_CALL_UNAVAILABLE: "error.direct_call_unavailable",
    ErrorCode.DIRECT_CALL_FULL: "error.direct_call_full",
    ErrorCode.HOLIDAY_CALENDAR_NOT_FOUND: "error.not_found.text",
    ErrorCode.HOLIDAY_CALENDAR_IN_USE: "admin.form.error.calendar_in_use",
    ErrorCode.HOLIDAY_NOT_FOUND: "error.not_found.text",
    ErrorCode.GROUP_CLOSED: "error.group_closed",
    ErrorCode.VIDEO_UNAVAILABLE: "error.video_unavailable",
    ErrorCode.CLOSURE_EXISTS: "admin.form.error.closure_exists",
    ErrorCode.CLOSURE_NOT_FOUND: "error.not_found.text",
    ErrorCode.SCENARIO_NOT_FOUND: "error.not_found.text",
    ErrorCode.API_CLIENT_NOT_FOUND: "error.not_found.text",
    ErrorCode.IDENTITY_PROVIDER_NOT_FOUND: "error.not_found.text",
    ErrorCode.IDENTITY_PROVIDER_LIMIT_REACHED: "admin.form.error.identity_provider_limit",
    ErrorCode.ISSUER_TAKEN: "admin.form.error.issuer_taken",
    ErrorCode.LOG_DESTINATION_INVALID: "admin.form.error.log_destination_invalid",
    ErrorCode.LOG_DESTINATION_INSECURE: "admin.form.error.log_destination_insecure",
    ErrorCode.LOG_DESTINATION_NOT_FOUND: "error.not_found.text",
    ErrorCode.LOG_DESTINATION_NAME_TAKEN: "admin.form.error.log_destination_name_taken",
    ErrorCode.LOG_SHIPPING_OFF: "admin.form.error.log_shipping_off",
    ErrorCode.DISCOVERY_REFUSED: "admin.form.error.discovery_refused",
    ErrorCode.CHANNEL_NOT_CONFIGURED: "error.invalid_request",
    ErrorCode.REMINDER_EXISTS: "admin.form.error.reminder_exists",
    ErrorCode.REMINDER_NOT_FOUND: "error.not_found.text",
    ErrorCode.UPDATE_NOT_AVAILABLE: "admin.form.error.update_not_available",
    ErrorCode.UPDATE_IN_PROGRESS: "admin.form.error.update_in_progress",
    ErrorCode.UPDATE_REQUEST_NOT_FOUND: "error.not_found.text",
    ErrorCode.PLANNER_TOO_LATE: "admin.form.error.planner_too_late",
    ErrorCode.MOVE_CAUSES_SHORTFALL: "admin.form.error.move_causes_shortfall",
    ErrorCode.SLOT_CHANGED: "admin.form.error.slot_changed",
    ErrorCode.ROLE_NOT_FOUND: "error.not_found.text",
    ErrorCode.ROLE_INVALID: "admin.form.error.role_invalid",
    ErrorCode.ROLE_CHANGED: "admin.form.error.role_changed",
    ErrorCode.POOL_STAFFING_CHANGED: "admin.pool_staffing.error.changed",
    ErrorCode.LEASE_EXPIRED: "error.lease_expired",
    ErrorCode.START_REFUSED: "error.start_refused",
    ErrorCode.ON_DEMAND_FULL: "error.on_demand_full",
    ErrorCode.ON_DEMAND_UNAVAILABLE: "error.on_demand_unavailable",
    ErrorCode.NOT_CHECKED_IN: "error.not_checked_in",
    ErrorCode.REQUEST_NOT_FOUND: "error.not_found.text",
    ErrorCode.REQUEST_IN_PROGRESS: "error.request_in_progress",
    ErrorCode.REQUEST_NOT_STARTED: "error.request_not_started",
    ErrorCode.CLAIM_VALUE_TAKEN: "admin.form.error.claim_value_taken",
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
    ErrorCode.STAFF_NOT_FOUND: "error.not_found.text",
    ErrorCode.STAFF_MAIL_FAILED: "admin.form.error.staff_mail_failed",
    ErrorCode.LOGIN_REFUSED: "admin.login_failed.text",
    ErrorCode.MAINTENANCE: "error.maintenance",
    ErrorCode.MAINTENANCE_FROM_ENVIRONMENT: "admin.form.error.maintenance_from_environment",
    ErrorCode.QUEUE_NOT_ENABLED: "error.not_found.text",
    ErrorCode.STAFF_VIEW_OFF: "error.not_found.text",
    ErrorCode.QUEUE_EMPTY: "error.queue_empty",
    ErrorCode.ALREADY_CLAIMED: "error.already_claimed",
    ErrorCode.HELD_BY_CONTACT_CENTER: "error.held_by_contact_center",
    ErrorCode.CONTACT_CENTER_TASK_HELD: "error.held_by_contact_center",  # a job's, never shown
    ErrorCode.FREE_PICK_NOT_ALLOWED: "error.free_pick_not_allowed",
    ErrorCode.NOT_CLAIMED: "error.not_claimed",
    ErrorCode.NOT_ELIGIBLE: "error.not_eligible",
    ErrorCode.SETTING_NOT_EDITABLE: "admin.form.error.setting_not_editable",
    ErrorCode.SETTING_LOCKED: "admin.form.error.setting_locked",
    ErrorCode.SETTING_INVALID: "admin.form.error.setting_invalid",
    ErrorCode.SETTING_COMBINATION: "admin.form.error.setting_combination",
    ErrorCode.SETTING_EXPIRY: "admin.form.error.setting_expiry",
    ErrorCode.INVALID_FORM_FIELD: "admin.form.error.invalid_form_field",
    ErrorCode.FORM_FIELD_FORBIDDEN: "admin.form.error.form_field_forbidden",
    ErrorCode.INVALID_ANSWER: "error.invalid_answer",
    ErrorCode.SETTING_NO_KEY: "admin.form.error.setting_no_key",
    ErrorCode.APPROVAL_REQUIRED: "admin.form.error.approval_required",
    ErrorCode.APPROVAL_NOT_OFF: "admin.form.error.approval_not_off",
    ErrorCode.APPROVAL_NEEDS_SECOND: "admin.form.error.approval_needs_second",
    ErrorCode.APPROVAL_NEEDS_RECIPIENT: "admin.form.error.approval_needs_recipient",
    ErrorCode.APPROVAL_SAME_PERSON: "admin.form.error.approval_same_person",
    ErrorCode.HELD_CHANGE_GONE: "admin.form.error.held_change_gone",
    ErrorCode.HELD_CHANGE_NOT_YOURS: "admin.form.error.held_change_not_yours",
    ErrorCode.HELD_CHANGE_STALE: "admin.form.error.held_change_stale",
    ErrorCode.HELD_CHANGE_LIMIT: "admin.form.error.held_change_limit",
    ErrorCode.HELD_CHANGE_WAITS: "admin.form.error.held_change_waits",
    ErrorCode.SETTING_NOT_LOCKED: "admin.form.error.setting_not_locked",
    ErrorCode.NOTHING_TO_RETRY: "admin.done.retry_not_possible",
    ErrorCode.LOGIN_LOCKOUT: "admin.form.error.login_lockout",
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
    # ADR 0129 step 2a: the proxy wrote no report, so its host list is unknown.
    ErrorCode.PROXY_NOT_REPORTING: "admin.form.error.proxy_not_reporting",
    # ADR 0089, ADR 0099: the configuration document (codes keep their old names).
    ErrorCode.CONFIGURATION_PASSPHRASE_SHORT: "admin.form.error.configuration_passphrase_short",
    ErrorCode.CONFIGURATION_PASSPHRASE_WRONG: "admin.form.error.configuration_passphrase_wrong",
    ErrorCode.CONFIGURATION_PLAINTEXT_DISABLED: "admin.form.error.configuration_plaintext_disabled",
    ErrorCode.CONFIGURATION_PLAINTEXT_UNCONFIRMED: (
        "admin.form.error.configuration_plaintext_unconfirmed"
    ),
    ErrorCode.CONFIGURATION_PACKAGE_INVALID: "admin.form.error.configuration_package_invalid",
    ErrorCode.CONFIGURATION_PACKAGE_TOO_LARGE: "admin.form.error.configuration_package_too_large",
    # ADR 0099: the configuration document.
    ErrorCode.CONFIGURATION_FORMAT_UNSUPPORTED: "admin.form.error.configuration_format_unsupported",
    ErrorCode.CONFIGURATION_UNKNOWN_FIELD: "admin.form.error.configuration_unknown_field",
    ErrorCode.CONFIGURATION_OBJECT_EXISTS: "admin.form.error.configuration_object_exists",
    ErrorCode.CONFIGURATION_OBJECT_MISSING: "admin.form.error.configuration_object_missing",
    ErrorCode.CONFIGURATION_OUT_OF_SCOPE: "admin.form.error.configuration_out_of_scope",
    ErrorCode.SCENARIO_NAME_TAKEN: "admin.form.error.scenario_name_taken",
    ErrorCode.ALERT_TARGET_TAKEN: "admin.form.error.alert_target_taken",
    ErrorCode.CONFIGURATION_PLAN_STALE: "admin.form.error.configuration_plan_stale",
    ErrorCode.CONFIGURATION_TOO_MANY_CHANGES: "admin.form.error.configuration_too_many_changes",
    ErrorCode.CONFIGURATION_OBJECT_IN_USE: "admin.form.error.configuration_object_in_use",
    ErrorCode.CONFIGURATION_CAPACITY_BELOW_BOOKED: (
        "admin.form.error.configuration_capacity_below_booked"
    ),
    ErrorCode.CONFIGURATION_REVISION_PUBLISHED: (
        "admin.form.error.configuration_revision_published"
    ),
    ErrorCode.CONFIGURATION_DRAFT_FLOW_IN_USE: ("admin.form.error.configuration_draft_flow_in_use"),
    ErrorCode.CONFIGURATION_POOL_WITHOUT_CODE: ("admin.form.error.configuration_pool_without_code"),
}

FIELD_ERROR_KEYS: dict[str, str] = {
    "first_name": "error.field.first_name",
    "last_name": "error.field.last_name",
    "email": "error.field.email",
    "phone": "error.field.phone",
}

HTTP_STATUS: dict[ErrorCode, int] = {
    ErrorCode.TENANT_BOUNDARY: 404,  # ADR 0138 point 6: another organisation's row is not there
    ErrorCode.INVALID_CONTACT: 422,
    ErrorCode.INVALID_ANSWER: 422,
    ErrorCode.INVALID_FORM_FIELD: 422,
    ErrorCode.FORM_FIELD_FORBIDDEN: 422,
    ErrorCode.INVALID_RANGE: 400,
    ErrorCode.FLOW_NOT_AVAILABLE: 422,
    ErrorCode.FLOW_DEFAULT_AMBIGUOUS: 500,
    ErrorCode.GROUP_NOT_FOUND: 404,
    ErrorCode.BOOKING_NOT_FOUND: 404,
    ErrorCode.LINK_REQUIRED: 403,
    ErrorCode.SCHEDULE_ITEM_NOT_FOUND: 404,
    ErrorCode.REMINDER_NOT_FOUND: 404,
    ErrorCode.ORGANISATION_NOT_FOUND: 404,
    ErrorCode.HOLIDAY_CALENDAR_NOT_FOUND: 404,
    ErrorCode.HOLIDAY_NOT_FOUND: 404,
    ErrorCode.CLOSURE_NOT_FOUND: 404,
    ErrorCode.SCENARIO_NOT_FOUND: 404,
    ErrorCode.API_CLIENT_NOT_FOUND: 404,
    ErrorCode.IDENTITY_PROVIDER_NOT_FOUND: 404,
    ErrorCode.LOG_DESTINATION_NOT_FOUND: 404,
    ErrorCode.UPDATE_REQUEST_NOT_FOUND: 404,
    ErrorCode.ROLE_NOT_FOUND: 404,
    ErrorCode.REQUEST_NOT_FOUND: 404,
    ErrorCode.QUEUE_NOT_ENABLED: 404,
    ErrorCode.STAFF_VIEW_OFF: 404,
    ErrorCode.NOT_PERMITTED: 403,
    ErrorCode.DATABASE_BUSY: 503,
    ErrorCode.MAINTENANCE: 503,
    ErrorCode.INVALID_CONFIGURATION: 500,
}
"""Codes not listed here are conflicts with the current state: HTTP 409."""


@dataclass(frozen=True)
class FormError:
    """One message for the error summary; ``field`` links it to an input (or ``None``)."""

    field: str | None
    message: str


def status_for(error: DomainError) -> int:
    """Return the HTTP status for a domain error."""
    return HTTP_STATUS.get(error.code, 409)


def form_errors(error: DomainError, _: BoundGettext) -> list[FormError]:
    """Return the translated messages for ``error``, linked to a field when it names one."""
    if error.field in FIELD_ERROR_KEYS:
        return [FormError(error.field, _(FIELD_ERROR_KEYS[error.field]))]
    return [FormError(None, _(ERROR_KEYS[error.code]))]
