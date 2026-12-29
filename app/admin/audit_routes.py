"""The audit log page: admin actions and system events, exact per level (ADR 0014, 0031).

Every admin with ``audit.view`` gets the same page; what it lists is their scope and nothing
above it: a group admin sees the events of their own groups, an organisation admin also the
organisation's own events, the superuser also global ones. The filters (source, problems
only, group, booking) are a GET form without JavaScript and only narrow that scope; unknown
or empty values are ignored, never an error. Reasons and error codes are shown next to the
outcome, so a failing reminder says why. A booking id links to the booking's timeline when
the admin may view it.

    GET /admin/audit?source=system&problems=1&group=demo&booking=42     audit.view
    GET /admin/audit?level=warning&category=security&from=2026-10-01&to=2026-10-28&trace=…
    GET /admin/audit/export.csv?<the same parameters>                    audit.export
    POST /admin/audit/diagnostics        target=group:<slug>|org:<slug>   diagnostics.manage
    POST /admin/audit/diagnostics/off    target=…                         diagnostics.manage

ADR 0040, part 3: filters for minimum level, category, period (days in ``ADMIN_TIMEZONE``) and
trace id; a trace id shows the whole chain of one request or job. The export writes exactly
the current filter inside the admin's scope as CSV (``app.domain.audit_export``, written by
``app.domain.csv_export``) and is itself an audit event, so only the portal itself may ask for
it (``SameOrigin``); an export over a limit is refused on the page, never cut short: the export
sends the admin back to the page with the reason (``refused``), so nothing at the export's own
address can run it again.

ADR 0040, part 4: the superuser switches diagnostic mode on for one group or organisation
(``app.domain.diagnostics``); the page lists the modes that are on, each with when it ends.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request
from starlette.responses import HTMLResponse, Response

from app.admin.authz import AdminContext, RequirePermission, admin_service, can_function
from app.admin.forms import (
    Option,
    done_message,
    raise_refusal,
    read_form,
    redirect_done,
    redirect_refused,
    refused_message,
)
from app.admin.pages import Locale, SameOrigin, admin_moment
from app.admin.pages import page as _page
from app.admin.planner_routes import REASON_LABELS as CHANGE_REASON_LABELS
from app.domain import request_queue, staff
from app.domain.activity_alert import CHANGES_ALERT, REVEALS_ALERT
from app.domain.admin import (
    AMBIGUOUS_CLAIMS_EVENT,
    ANONYMOUS,
    AUDIT_LOG_LIMIT,
    ENTITLEMENT_MISMATCH_EVENT,
    ENTITLEMENT_REFUSED_EVENT,
    LOGIN_EVENT,
    LOGOUT_EVENT,
)
from app.domain.admin_session_service import (
    SESSION_ENDED_EVENT,
    SESSIONS_ENDED_ALL_EVENT,
    SESSIONS_ENDED_BY_ADMIN_EVENT,
    SESSIONS_ENDED_BY_SELF_EVENT,
)
from app.domain.alerts import (
    BOOKING_WAVE_EVENT,
    BOOKING_WAVE_REASON,
    QUEUE_WAIT_EVENT,
    QUEUE_WAIT_OVER,
    RECOVERY_EVENT,
)
from app.domain.api_access import CALL_EVENT, MISUSE_EVENT, TOKEN_EVENT
from app.domain.audit import (
    SUBJECT_ACTIONS,
    SYSTEM_ACTOR,
    AuditEntry,
    AuditFilter,
    Category,
    Level,
    Outcome,
    Source,
    Subject,
)
from app.domain.authorization import (
    API_SCOPES,
    ApiScope,
    Permission,
    Principal,
    Reason,
    Role,
    Target,
    decide,
)
from app.domain.auto_rebooking import AUTO_PROPOSAL_EVENT, REVIEW_WAITING_EVENT
from app.domain.booking import ChangeReason
from app.domain.csv_export import ExportLimits, ExportRefusal, ExportRefused
from app.domain.diagnostics import BRAKE_EVENT, DiagnosticsService
from app.domain.errors import DomainError
from app.domain.event_context import TRACE_ID
from app.domain.event_schema import rfc3339
from app.domain.held_change_service import (
    BY_PROPOSER,
    BY_RECIPIENT,
    BY_SUPERUSER,
    INTERRUPTED,
    NOT_IN_TIME,
    SECOND_PERSON,
    TWO_PEOPLE_NOW,
    WITHOUT_SECOND,
)
from app.domain.idp_mapping import EXPORTED_EVENT, GROUP_IDP_KEY_CHANGED
from app.domain.integration_check import (
    CHECK_EVENT,
    DELIVERY_TEST_EVENT,
    REGISTRATIONS_CHECK_EVENT,
    SERVICE_APP_CHECK_EVENT,
)
from app.domain.maintenance import OVERDUE_EVENT, MaintenanceReason
from app.domain.organisations import IDP_KEY_CHANGED as ORGANISATION_IDP_KEY_CHANGED
from app.domain.participant_contact import PROOF_EVENT
from app.domain.ports import Clock
from app.domain.protection_watch import (
    ALERT_BOT,
    ALERT_MAIL,
    ALERT_TARGET,
    APPROVAL,
    LOG_DESTINATION,
    PROTECTION_WEAKENED,
)
from app.domain.request_log import REQUEST_EVENT
from app.domain.roles import ROLE_CREATED, ROLE_DELETED, ROLE_UPDATED
from app.domain.scheduling import GroupSummary
from app.domain.security_log import (
    CROSS_SITE,
    DATABASE_ERROR,
    DATABASE_FAILED,
    HONEYPOT,
    INVALID_SIGNATURE,
    MANY_FINDINGS,
    ORIGIN_MISMATCH,
    RATE_LIMITED,
    REQUEST_REJECTED,
    TOKEN_REFRESH_FAILED,
    TOKEN_REJECTED,
    TOO_MANY_REQUESTS,
    UNKNOWN_MANAGEMENT_LINK,
    UNKNOWN_TOKEN,
    WEBHOOK_REJECTED,
)
from app.domain.storage import (
    DATABASE_TOO_LARGE,
    FREE_SPACE_CRITICAL,
    FREE_SPACE_LOW,
    STORAGE_EVENT,
)
from app.domain.webex_connection_service import MOVED_EVENT
from app.i18n import BoundGettext
from app.web.authz_labels import (
    API_SCOPE_LABELS,
    OUTCOME_LABELS,
    PERMISSION_LABELS,
    ROLE_LABELS,
)
from app.web.locale import RequestLocale
from app.web.log_event_labels import LOG_EVENT_LABELS
from app.web.organisation_settings import settings_for

router = APIRouter(prefix="/admin", include_in_schema=False)

DATE_LENGTH = len("2026-10-28")

EVENT_LABELS: dict[str, str] = {
    LOGIN_EVENT: "audit.event.login",
    LOGOUT_EVENT: "audit.event.logout",
    TOKEN_EVENT: "audit.event.api_token",
    CALL_EVENT: "audit.event.api_call",
    # ADR 0039: changes to custom roles (global, so only the superuser sees them here; the
    # matrix page shows the same history to every admin).
    ROLE_CREATED: "audit.event.role_created",
    ROLE_UPDATED: "audit.event.role_updated",
    ROLE_DELETED: "audit.event.role_deleted",
    # System events (ADR 0031): one per job type.
    "job.create_video_room": "audit.job.create_video_room",
    "job.delete_video_room": "audit.job.delete_video_room",
    "job.send_confirmation": "audit.job.send_confirmation",
    "job.send_change": "audit.job.send_change",
    "job.send_reminder": "audit.job.send_reminder",
    "job.send_cancellation": "audit.job.send_cancellation",
    "job.dispatch_wxcc_task": "audit.job.dispatch_wxcc_task",  # events of before ADR 0032
    "job.dispatch_contact_center_task": "audit.job.dispatch_wxcc_task",
    "job.end_wxcc_task": "audit.job.end_wxcc_task",
    "job.purge_pii": "audit.job.purge_pii",
    "job.send_suspension": "audit.job.send_suspension",
    "job.send_closure_update": "audit.job.send_closure_update",
    "job.send_reinstatement": "audit.job.send_reinstatement",
    # ADR 0044: one planner made many changes, or one person asked for many participants'
    # contact details (§2), within an hour.
    CHANGES_ALERT.action: "audit.event.planner_changes_alert",
    REVIEW_WAITING_EVENT: "audit.event.planner_auto_review_waiting",
    AUTO_PROPOSAL_EVENT: "audit.event.planner_auto_proposal",
    REVEALS_ALERT.action: "audit.event.contact_reveals_alert",
    PROOF_EVENT: "audit.event.contact_proof_required",
    MISUSE_EVENT: "audit.event.api_credential_misused",
    PROTECTION_WEAKENED: "audit.event.protection_weakened",
    # ADR 0049: entitlements and IdP values.
    ENTITLEMENT_REFUSED_EVENT: "audit.event.entitlement_refused",
    ENTITLEMENT_MISMATCH_EVENT: "audit.event.entitlement_mismatch",
    AMBIGUOUS_CLAIMS_EVENT: "audit.event.ambiguous_claims",
    ORGANISATION_IDP_KEY_CHANGED: "audit.event.organisation_idp_key_changed",
    GROUP_IDP_KEY_CHANGED: "audit.event.group_idp_key_changed",
    EXPORTED_EVENT: "audit.event.idp_mapping_exported",
    # Storage watch (ADR 0040): global, so only the superuser sees it.
    STORAGE_EVENT: "audit.event.storage_check",
    # Staff directory (ADR 0046): first login, and roles or memberships changed at login.
    staff.CREATED_EVENT: "audit.event.staff_created",
    staff.CHANGED_EVENT: "audit.event.staff_changed",
    # ADR 0046 step 2: suspended, reinstated, erased (by the superuser or by the retention job).
    staff.SUSPENDED_EVENT: "audit.event.staff_suspended",
    staff.REINSTATED_EVENT: "audit.event.staff_reinstated",
    staff.ERASED_EVENT: "audit.event.staff_erased",
    staff.EXPORTED_EVENT: "audit.event.staff_exported",
    staff.SCREEN_NAME_EVENT: "audit.event.staff_screen_name_changed",
    # Admin sessions (ADR 0098): the system ended one, a person ended theirs, an administrator
    # ended a person's, or all were ended at once.
    SESSION_ENDED_EVENT: "audit.event.session_ended",
    SESSIONS_ENDED_ALL_EVENT: "audit.event.sessions_ended_all",
    SESSIONS_ENDED_BY_SELF_EVENT: "audit.event.sessions_ended_by_self",
    SESSIONS_ENDED_BY_ADMIN_EVENT: "audit.event.sessions_ended_by_admin",
    # ADR 0038: maintenance on longer than the alert threshold (global).
    OVERDUE_EVENT: "audit.event.maintenance_overdue",
    # ADR 0061 OV-7: an own queue's longest wait crossed the warning threshold (at the group).
    QUEUE_WAIT_EVENT: "audit.event.queue_wait",
    # ADR 0121 step 5e: a service has work in recovery, or none any more (at the group).
    RECOVERY_EVENT: "audit.event.request_recovery",
    # ADR 0160: a service got far more new bookings than usual, or no longer (at the group).
    BOOKING_WAVE_EVENT: "audit.event.booking_wave",
    # ADR 0065: "Koppeling controleren", by hand or by the worker (at the group).
    CHECK_EVENT: "audit.event.integration_check",
    # ADR 0082: the Service App check from Koppelingen (global).
    SERVICE_APP_CHECK_EVENT: "audit.event.integration_service_app_check",
    # ADR 0131 point 3: a contact center's Service App became the Webex connection (organisation).
    MOVED_EVENT: "audit.event.integration_moved",
    # The registration check and delivery self-test from Koppelingen (global).
    REGISTRATIONS_CHECK_EVENT: "audit.event.integration_registrations_check",
    DELIVERY_TEST_EVENT: "audit.event.integration_delivery_test",
    # ADR 0068: every request to Webex and WxCC for a booking.
    REQUEST_EVENT: "audit.event.integration_request",
    # Security events (ADR 0034): global, deduplicated per window.
    WEBHOOK_REJECTED: "audit.event.webhook_rejected",
    TOKEN_REFRESH_FAILED: "audit.event.token_refresh",
    # ADR 0053: attempts on public entry points.
    RATE_LIMITED: "audit.event.rate_limited",
    REQUEST_REJECTED: "audit.event.request_rejected",
    TOKEN_REJECTED: "audit.event.token_rejected",
    DATABASE_ERROR: "audit.event.database_error",
    # Diagnostic mode (ADR 0040, part 4).
    "job.run": "audit.event.job_run",
    BRAKE_EVENT: "audit.event.diagnostics_brake",
}
"""Readable label per event key that is not a permission."""

DETAIL_LABELS: dict[str, str] = {
    # ADR 0089: the configuration package, exported or imported (an import is no longer made,
    # but earlier events keep their label).
    "configuration.export": "admin.audit.detail.configuration_export",
    "configuration.import": "admin.audit.detail.configuration_import",
    # ADR 0068: a meeting or work item job planned again from the booking page.
    "retry.create_video_room": "admin.audit.detail.retry_create_video_room",
    "retry.dispatch_wxcc_task": "admin.audit.detail.retry_dispatch_wxcc_task",  # events before 0.7
    "retry.dispatch_contact_center_task": "admin.audit.detail.retry_dispatch_wxcc_task",
    # ADR 0084: the group was archived (action group.delete).
    "archived": "admin.audit.detail.archived",
    "deleted": "admin.audit.detail.deleted",
    "rule.add": "admin.audit.detail.rule_add",
    "rule.edit": "admin.audit.detail.rule_edit",
    "rule.remove": "admin.audit.detail.rule_remove",
    "rule.split": "admin.audit.detail.rule_split",
    "override.add": "admin.audit.detail.override_add",
    "override.remove": "admin.audit.detail.override_remove",
    "override.edit": "admin.audit.detail.override_edit",
    "name": "admin.field.name",
    "timezone": "admin.field.timezone",
    "slot_minutes": "admin.field.slot_minutes",
    "min_notice_minutes": "admin.field.min_notice_minutes",
    "horizon_days": "admin.field.horizon_days",
    "phone_mode": "admin.field.phone_mode",
    "dispatch_lead_minutes": "admin.field.dispatch_lead_minutes",
    "dispatch_kind": "admin.field.dispatch_kind",
    "participant_change_lead_minutes": "admin.field.participant_change_lead_minutes",
    "planner_change_min_lead_minutes": "admin.field.planner_change_min_lead_minutes",
    "queue_visible_from_minutes": "admin.field.queue_visible_from_minutes",
    "queue_free_pick_allowed": "admin.field.queue_free_pick_allowed",
    "max_bookings_per_email": "admin.field.max_bookings_per_email",
    "reschedule_auto_send": "admin.field.reschedule_auto_send",
    "reschedule_auto_delay_minutes": "admin.field.reschedule_auto_delay_minutes",
    "reschedule_auto_max_bookings": "admin.field.reschedule_auto_max_bookings",
    "calendar_invite_address": "admin.field.calendar_invite_address",
    "video_host_email": "admin.field.video_host_email",
    # ADR 0032: the routing is one setting; changes audited before it name the three fields.
    "contact_center": "admin.field.contact_center",
    "wxcc_business_address": "admin.field.wxcc_business_address",
    "wxcc_channel": "admin.field.wxcc_channel",
    "wxcc_routing_value": "admin.field.wxcc_routing_value",
    "direct_call_enabled": "admin.field.direct_call_enabled",
    "embedding_enabled": "admin.field.embedding_enabled",
    "trial_call_enabled": "admin.field.trial_call_enabled",
    "join_client": "admin.field.join_client",
    "embedded_call_webex_option": "admin.field.embedded_call_webex_option",
    "trial_call_minutes": "admin.field.trial_call_minutes",
    "trial_calls_per_booking": "admin.field.trial_calls_per_booking",
    "not_picked_up_minutes": "admin.field.not_picked_up_minutes",
    "direct_call_max_concurrent": "admin.field.direct_call_max_concurrent",
    "display_name": "admin.branding.display_name",
    "accent_color": "admin.branding.accent_color",
    "logo": "admin.branding.logo",
    "logo.remove": "admin.audit.detail.logo_remove",
    "theme": "admin.branding.colours_shape",
    "header_style": "admin.branding.header_style",
    "theme_file": "admin.branding.theme_file",
    "font.text": "admin.branding.font.text",
    "font.text-bold": "admin.branding.font.text_bold",
    "font.heading": "admin.branding.font.heading",
    "font.text.remove": "admin.audit.detail.font_remove.text",
    "font.text-bold.remove": "admin.audit.detail.font_remove.text_bold",
    "font.heading.remove": "admin.audit.detail.font_remove.heading",
    "closure.start": "admin.audit.detail.closure_start",
    "closure.update": "admin.audit.detail.closure_update",
    "closure.lift": "admin.audit.detail.closure_lift",
    "closure.image.update": "admin.audit.detail.closure_image_update",
    "closure.image.remove": "admin.audit.detail.closure_image_remove",
    "closure.scenario.create": "admin.audit.detail.scenario_create",
    "closure.scenario.update": "admin.audit.detail.scenario_update",
    "closure.scenario.delete": "admin.audit.detail.scenario_delete",
    "closure.scenario.contacts": "admin.audit.detail.scenario_contacts",
    "closure.scenario.image": "admin.audit.detail.scenario_image",
    "closure.scenario.image.remove": "admin.audit.detail.scenario_image_remove",
    "booking.reinstate": "admin.audit.detail.booking_reinstate",
    "booking.reinstate_all": "admin.audit.detail.booking_reinstate_all",
    "booking.cancel": "admin.audit.detail.booking_cancel",
    "booking.cancel_all": "admin.audit.detail.booking_cancel_all",
    "booking.move": "admin.audit.detail.booking_move",
    "planner.move": "admin.audit.detail.planner_move",
    "booking.confirmed_by_staff": "admin.audit.detail.booking_confirmed_by_staff",
    "booking.contact_viewed": "admin.audit.detail.booking_contact_viewed",
    "planner.cancel": "admin.audit.detail.planner_cancel",
    "planner.rebook": "admin.audit.detail.planner_rebook",
    "bulk": "admin.audit.detail.bulk",
    "shortfall.accept": "admin.audit.detail.shortfall_accept",
    "client.create": "admin.audit.detail.client_create",
    "client.rotate": "admin.audit.detail.client_rotate",
    "client.enable": "admin.audit.detail.client_enable",
    "client.disable": "admin.audit.detail.client_disable",
    "client.revoke_tokens": "admin.audit.detail.client_revoke_tokens",
    "client.delete": "admin.audit.detail.client_delete",
    "groups": "admin.api.groups",
    "scopes": "admin.api.scopes",
    "networks": "admin.api.networks",
    # ADR 0121: skills, capacity pools and the skills of a person (action skills.manage or
    # capacity.manage; the codes and numbers follow as values).
    "skill.created": "admin.audit.detail.skill_created",
    "skill.changed": "admin.audit.detail.skill_changed",
    "skill.archived": "admin.audit.detail.skill_archived",
    "capacity_pool.created": "admin.audit.detail.capacity_pool_created",
    "capacity_pool.changed": "admin.audit.detail.capacity_pool_changed",
    "capacity_pool.archived": "admin.audit.detail.capacity_pool_archived",
    "staff_skills.changed": "admin.audit.detail.staff_skills_changed",
    # ADR 0122 step 4: the staffing of a counted pool (action capacity.manage; the pool follows).
    "pool_staffing.timezone": "admin.audit.detail.pool_staffing_timezone",
    "pool_staffing.max_waiting": "admin.audit.detail.pool_staffing_max_waiting",
    "pool_staffing.rule_add": "admin.audit.detail.pool_staffing_rule_add",
    "pool_staffing.rule_edit": "admin.audit.detail.pool_staffing_rule_edit",
    "pool_staffing.rule_split": "admin.audit.detail.pool_staffing_rule_split",
    "pool_staffing.rule_remove": "admin.audit.detail.pool_staffing_rule_remove",
    "pool_staffing.override_add": "admin.audit.detail.pool_staffing_override_add",
    "pool_staffing.override_edit": "admin.audit.detail.pool_staffing_override_edit",
    "pool_staffing.override_remove": "admin.audit.detail.pool_staffing_override_remove",
    # ADR 0121 step 2d: the flows of a service (action group.edit; the code and a revision follow).
    "flow.created": "admin.audit.detail.flow_created",
    "flow.draft_saved": "admin.audit.detail.flow_draft_saved",
    "flow.published": "admin.audit.detail.flow_published",
    "flow.draft_discarded": "admin.audit.detail.flow_draft_discarded",
    "flow.activated": "admin.audit.detail.flow_activated",
    "flow.archived": "admin.audit.detail.flow_archived",
    "api.enabled": "admin.api.enabled",
    "api.docs_public": "admin.api.docs_public",
    "channel:email": "admin.audit.detail.channel_email",
    "channel:sms": "admin.audit.detail.channel_sms",
    # ADR 0038: switching maintenance mode, and changes refused while it is on.
    "maintenance.on": "admin.audit.detail.maintenance_on",
    "maintenance.off": "admin.audit.detail.maintenance_off",
    "maintenance.refused": "admin.audit.detail.maintenance_refused",
    "source:webex": "admin.audit.detail.source_webex",
    "source:wxcc": "admin.audit.detail.source_wxcc",
    "surface:web": "admin.audit.detail.surface_web",
    "surface:agent": "admin.audit.detail.surface_agent",
    "surface:links": "admin.audit.detail.surface_links",
    "surface:widget": "admin.audit.detail.surface_widget",
    # What services write as the first word of a detail; its code or versions follow.
    "queue.claimed": "admin.audit.detail.queue_claimed",
    "queue.released": "admin.audit.detail.queue_released",
    "queue.checked_in": "admin.audit.detail.queue_checked_in",
    "queue.started": "admin.audit.detail.queue_started",
    "queue.started_in_conflict": "admin.audit.detail.queue_started_in_conflict",
    "queue.completed": "admin.audit.detail.queue_completed",
    "request.cancel": "admin.audit.detail.request_cancel",
    "fallback.on": "admin.audit.detail.fallback_on",
    "fallback.off": "admin.audit.detail.fallback_off",
    "holiday.add": "admin.audit.detail.holiday_add",
    "holiday.remove": "admin.audit.detail.holiday_remove",
    "holiday.open": "admin.audit.detail.holiday_open",
    "holiday.close": "admin.audit.detail.holiday_close",
    "calendar.add": "admin.audit.detail.calendar_add",
    "calendar.rename": "admin.audit.detail.calendar_rename",
    "calendar.remove": "admin.audit.detail.calendar_remove",
    "subject.add": "admin.audit.detail.subject_add",
    "subject.update": "admin.audit.detail.subject_update",
    "subject.remove": "admin.audit.detail.subject_remove",
    "subject.move": "admin.audit.detail.subject_move",
    "field.add": "admin.audit.detail.field_add",
    "field.update": "admin.audit.detail.field_update",
    "field.retire": "admin.audit.detail.field_retire",
    "field.move": "admin.audit.detail.field_move",
    "update.request": "admin.audit.detail.update_request",
    "update.auto_request": "admin.audit.detail.update_auto_request",
    "update.succeeded": "admin.audit.detail.update_succeeded",
    "update.failed": "admin.audit.detail.update_failed",
    "update.rolled_back": "admin.audit.detail.update_rolled_back",
    "restore.request": "admin.audit.detail.restore_request",
    "restore.succeeded": "admin.audit.detail.restore_succeeded",
    "restore.failed": "admin.audit.detail.restore_failed",
    "restore.rolled_back": "admin.audit.detail.restore_rolled_back",
    "version.changed": "admin.audit.detail.version_changed",
    "diagnostics.on": "admin.audit.detail.diagnostics_on",
    "diagnostics.off": "admin.audit.detail.diagnostics_off",
}
"""Readable label per audit detail key (changed field names and schedule actions)."""

COUNT_LABELS: dict[str, str] = {
    "bookings": "admin.audit.detail.bookings",
    "notified": "admin.audit.detail.notified",
    "file": "admin.audit.detail.file",
    "scenario": "admin.audit.detail.scenario",
    "attempt": "admin.audit.detail.attempt",
    "free_percent": "admin.audit.detail.free_percent",
    "database_mb": "admin.audit.detail.database_mb",
    "hours": "admin.audit.detail.hours",
    "changes": "admin.audit.detail.changes",
    "reveals": "admin.audit.detail.reveals",
    "suppressed": "admin.audit.detail.suppressed",
    "modes": "admin.audit.detail.modes",
    "sessions": "admin.audit.detail.sessions",
}
"""Readable label per counted audit detail, e.g. ``bookings:3`` (ADR 0024)."""

VALUE_LABELS: dict[str, str] = {
    staff.ROLE_ADDED: "admin.audit.detail.role_add",
    staff.ROLE_REMOVED: "admin.audit.detail.role_remove",
    staff.GRANT_ADDED: "admin.audit.detail.grant_add",
    staff.GRANT_REMOVED: "admin.audit.detail.grant_remove",
    # Events written before ADR 0049 recorded memberships without their role.
    "organisation.add": "admin.audit.detail.organisation_add",
    "organisation.remove": "admin.audit.detail.organisation_remove",
    "group.add": "admin.audit.detail.group_add",
    "group.remove": "admin.audit.detail.group_remove",
    # ADR 0121 step 7: work without an appointment; the value is the request's number.
    request_queue.CLAIMED: "admin.audit.detail.request_claimed",
    request_queue.RELEASED: "admin.audit.detail.request_released",
    request_queue.STARTED: "admin.audit.detail.request_started",
    request_queue.COMPLETED: "admin.audit.detail.request_completed",
    "language.add": "admin.audit.detail.language_add",
    "language.remove": "admin.audit.detail.language_remove",
    "language.enable": "admin.audit.detail.language_enable",
    "language.disable": "admin.audit.detail.language_disable",
    "skill": "admin.audit.detail.skill",
    "pool": "admin.audit.detail.pool",
    "staff": "admin.audit.detail.staff",
    "flow": "admin.audit.detail.flow",
    "revision": "admin.audit.detail.revision",
    "skill.add": "admin.audit.detail.skill_add",
    "skill.remove": "admin.audit.detail.skill_remove",
    "client": "admin.audit.detail.client",
    "reason": "admin.audit.detail.reason",
    "actor": "admin.audit.detail.actor",
    "subject": "admin.audit.detail.subject",
}
"""Readable label per audit detail with a code or slug, e.g. ``role.add:org_admin`` (ADR 0046)."""

REASON_LABELS: dict[str, str] = {
    Reason.NO_ROLE: "admin.audit.reason.no_role",
    Reason.NOT_PERMITTED: "admin.audit.reason.not_permitted",
    Reason.OUT_OF_SCOPE: "admin.audit.reason.out_of_scope",
    Reason.MAINTENANCE: "admin.audit.reason.maintenance",
    # ADR 0038: why maintenance was switched on (the reason codes of the switch).
    **{reason.value: f"admin.maintenance.reason.{reason.value}" for reason in MaintenanceReason},
    DATABASE_FAILED: "admin.audit.reason.database_error",
    "stale": "admin.audit.reason.stale",
    "no_recipient": "admin.audit.reason.no_recipient",
    "no_booking": "admin.audit.reason.no_booking",
    # ADR 0068: a meeting or work item job with nothing to do.
    "already_done": "admin.audit.reason.already_done",
    "no_video": "admin.audit.reason.no_video",
    "flow_without_video": "admin.audit.reason.flow_without_video",
    "own_queue": "admin.audit.reason.own_queue",
    "no_dispatch": "admin.audit.reason.no_dispatch",
    "channel_not_configured": "admin.audit.reason.channel_not_configured",
    FREE_SPACE_LOW: "admin.audit.reason.free_space_low",
    FREE_SPACE_CRITICAL: "admin.audit.reason.free_space_critical",
    QUEUE_WAIT_OVER: "admin.audit.reason.wait_over_warning",
    BOOKING_WAVE_REASON: "admin.audit.reason.far_above_usual",
    LOG_DESTINATION: "admin.audit.reason.log_destination_weakened",
    ALERT_MAIL: "admin.audit.reason.alert_mail_changed",
    ALERT_TARGET: "admin.audit.reason.alert_target_weakened",
    ALERT_BOT: "admin.audit.reason.alert_bot_changed",
    APPROVAL: "admin.audit.reason.approval_weakened",
    SECOND_PERSON: "admin.audit.reason.second_person",
    WITHOUT_SECOND: "admin.audit.reason.without_second_person",
    BY_RECIPIENT: "admin.audit.reason.recipient",
    BY_SUPERUSER: "admin.audit.reason.superuser",
    BY_PROPOSER: "admin.audit.reason.proposer",
    NOT_IN_TIME: "admin.audit.reason.not_in_time",
    TWO_PEOPLE_NOW: "admin.audit.reason.two_people_now",
    INTERRUPTED: "admin.audit.reason.interrupted",
    DATABASE_TOO_LARGE: "admin.audit.reason.database_too_large",
    INVALID_SIGNATURE: "admin.audit.reason.invalid_signature",
    "unauthorized": "admin.audit.reason.unauthorized",
    "unreachable": "admin.audit.reason.unreachable",
    TOO_MANY_REQUESTS: "admin.audit.reason.too_many_requests",
    HONEYPOT: "admin.audit.reason.honeypot",
    CROSS_SITE: "admin.audit.reason.cross_site",
    ORIGIN_MISMATCH: "admin.audit.reason.origin_mismatch",
    UNKNOWN_TOKEN: "admin.audit.reason.unknown_token",
    UNKNOWN_MANAGEMENT_LINK: "admin.audit.reason.unknown_management_link",
    MANY_FINDINGS: "admin.audit.reason.many_findings",  # ADR 0129 step 4
}
"""Readable explanation per known reason; any other code (an error code) is shown as is."""

ACTION_REASON_LABELS: dict[tuple[str, str], str] = {
    (WEBHOOK_REJECTED, "unknown_address"): "admin.audit.reason.webhook.unknown_address",
    (WEBHOOK_REJECTED, "network"): "admin.audit.reason.webhook.network",
    (WEBHOOK_REJECTED, "source_unknown"): "admin.audit.reason.webhook.source_unknown",
    (WEBHOOK_REJECTED, "rate"): "admin.audit.reason.webhook.rate",
    (WEBHOOK_REJECTED, "content_type"): "admin.audit.reason.webhook.content_type",
    (WEBHOOK_REJECTED, "too_large"): "admin.audit.reason.webhook.too_large",
    (WEBHOOK_REJECTED, "stale"): "admin.audit.reason.webhook.stale",
    (WEBHOOK_REJECTED, "malformed"): "admin.audit.reason.webhook.malformed",
}
"""Explanation of a reason under one action, looked up before ``REASON_LABELS``: a word such as
``rate`` or ``network`` means something only under its own event and must not label another."""

OUTCOME_TONES: dict[Outcome, str] = {
    Outcome.SUCCESS: "success",
    Outcome.DENIED: "danger",
    Outcome.FAILURE: "danger",
    Outcome.RETRY: "warning",
    Outcome.SKIPPED: "",
}
"""Chip colour per audit outcome; the outcome is always also written out (WCAG 1.4.1)."""

LEVEL_LABELS: dict[Level, str] = {
    Level.DEBUG: "admin.audit.level.debug",
    Level.INFO: "admin.audit.level.info",
    Level.WARNING: "admin.audit.level.warning",
    Level.ERROR: "admin.audit.level.error",
    Level.CRITICAL: "admin.audit.level.critical",
}
"""Label per minimum level in the filter (ADR 0040)."""

SUBJECT_LABELS: dict[Subject, str] = {
    Subject.UPDATES: "admin.audit.subject.updates",
    Subject.LOGIN: "admin.audit.subject.login",
    Subject.SETTINGS: "admin.audit.subject.settings",
    Subject.RIGHTS: "admin.audit.subject.rights",
    Subject.BOOKINGS: "admin.audit.subject.bookings",
    Subject.ORGANISATION: "admin.audit.subject.organisation",
    Subject.INTEGRATIONS: "admin.audit.subject.integrations",
}
"""Filter label per subject (ADR 0067)."""


def _subject_of(narrow: AuditFilter) -> Subject | None:
    """Return the subject whose prefixes ``narrow`` selects, if it is exactly one."""
    return next((s for s, prefixes in SUBJECT_ACTIONS.items() if prefixes == narrow.actions), None)


CATEGORY_LABELS: dict[Category, str] = {
    Category.AUDIT: "admin.audit.category.audit",
    Category.SYSTEM: "admin.audit.category.system",
    Category.SECURITY: "admin.audit.category.security",
    Category.DIAGNOSTIC: "admin.audit.category.diagnostic",
}
"""Label per category in the filter (ADR 0040)."""

EXPORT_REFUSALS: dict[str, str] = {
    ExportRefusal.TOO_MANY_DAYS: "admin.audit.export.too_many_days",
    ExportRefusal.TOO_MANY_ROWS: "admin.audit.export.too_many_rows",
}
"""Why an export was refused, per refusal code (every member; literal keys for the catalogue)."""


@dataclass(frozen=True)
class AuditView:
    """A translated audit event."""

    when: str
    utc: str
    actor: str
    action: str
    outcome: str
    target: str
    tone: str
    detail: str
    reason: str
    code: str
    booking_id: int | None
    booking_url: str | None
    trace_url: str | None
    message: str = ""


@dataclass(frozen=True)
class DiagnosticsView:
    """Diagnostic mode on the audit page, for the superuser.

    Attributes:
        active: The modes that are on: target label, value for the off button, end.
        targets: Every organisation and group it can be switched on for.
    """

    active: tuple[tuple[str, str, str], ...]
    targets: tuple[Option, ...]


@dataclass(frozen=True)
class FilterView:
    """The filter form: the choices and what is selected now."""

    levels: tuple[Option, ...]
    level: str
    categories: tuple[Option, ...]
    category: str
    groups: tuple[Option, ...]
    group: str
    problems: bool
    booking: str
    date_from: str
    date_to: str
    trace: str
    subjects: tuple[Option, ...]
    subject: str
    active: bool
    query: str
    """The current filter as a query string, for the export link."""


def _actor_label(entry: AuditEntry, _: BoundGettext) -> str:
    """Name the actor: display name, "not signed in", "system", or the subject."""
    if entry.event.actor == ANONYMOUS:
        return _("audit.actor.anonymous")
    if entry.event.source is Source.SYSTEM and entry.event.actor == SYSTEM_ACTOR:
        return _("audit.actor.system")
    if entry.actor_erased:
        return _("audit.actor.erased")
    return entry.actor_name or entry.event.actor


def _detail_label(detail: str, _: BoundGettext) -> str:
    """Translate an audit detail such as ``horizon_days,name`` into readable labels."""
    labels = []
    for key in (key for key in detail.split(",") if key):
        name, _sep, count = key.partition(":")
        if name in COUNT_LABELS and count.isdigit():
            labels.append(_(COUNT_LABELS[name], count=int(count)))
        elif name in VALUE_LABELS:
            value = count
            if count in set(Role):
                value = _(ROLE_LABELS[Role(count)])
            elif name == "reason" and count in set(ChangeReason):
                value = _(CHANGE_REASON_LABELS[ChangeReason(count)])
            labels.append(_(VALUE_LABELS[name], value=value))
        else:
            labels.append(_(DETAIL_LABELS[key]) if key in DETAIL_LABELS else key)
    return ", ".join(labels)


def _action_label(action: str, _: BoundGettext) -> str:
    """Translate an action: an event of the register, an API scope or a permission.

    An event key such as ``admin.login`` has its own label (``EVENT_LABELS``, or
    ``LOG_EVENT_LABELS`` for the rest of the register, ADR 0103 step 5); an unknown action is
    shown as its code.
    """
    if action in EVENT_LABELS:
        return _(EVENT_LABELS[action])
    if action in API_SCOPES:
        return _(API_SCOPE_LABELS[ApiScope(action)])
    if action in LOG_EVENT_LABELS:
        return _(LOG_EVENT_LABELS[action])
    try:
        return _(PERMISSION_LABELS[Permission(action)])
    except ValueError:
        return action


def _reason_label(action: str, reason: str, _: BoundGettext) -> str:
    """Explain a known reason, under its action first; an unknown one is shown as the code only."""
    key = ACTION_REASON_LABELS.get((action, reason)) or REASON_LABELS.get(reason)
    return _(key) if key else ""


def _booking_url(principal: Principal, entry: AuditEntry) -> str | None:
    """Link to the booking's timeline when the admin may view the group's bookings."""
    event = entry.event
    if event.booking_id is None or event.group is None or event.organisation is None:
        return None
    target = Target.for_group(event.group, event.organisation)
    if not decide(principal, Permission.BOOKINGS_VIEW, target).allowed:
        return None
    return f"/admin/groups/{event.group}/bookings/{event.booking_id}"


def _date(value: str | None) -> date | None:
    """Parse ``YYYY-MM-DD``; anything else is ignored."""
    try:
        return date.fromisoformat(value) if value and len(value) == DATE_LENGTH else None
    except ValueError:
        return None


def _midnight(day: date | None, zone: ZoneInfo) -> datetime | None:
    """Return the start of ``day`` in ``zone`` as UTC."""
    if day is None:
        return None
    return datetime.combine(day, time(), zone).astimezone(UTC)


@dataclass(frozen=True)
class AuditQuery:
    """The query parameters of the audit page and its export, as typed by the browser."""

    source: str | None = None
    problems: str | None = None
    group: str | None = None
    booking: str | None = None
    level: str | None = None
    category: str | None = None
    date_from: str | None = Query(default=None, alias="from")
    date_to: str | None = Query(default=None, alias="to")
    trace: str | None = None
    subject: str | None = None

    def narrow(self, groups: set[str], zone: ZoneInfo) -> AuditFilter:
        """Turn the parameters into a filter; unknown or empty values are ignored.

        Dates are days in the admin time zone; ``to`` includes the whole day.
        """
        until = _date(self.date_to)
        return AuditFilter(
            source=Source(self.source) if self.source in set(Source) else None,
            problems_only=self.problems == "1",
            group=self.group if self.group in groups else None,
            booking_id=(
                int(self.booking)
                if self.booking and self.booking.isdigit() and len(self.booking) <= 12
                else None
            ),
            min_level=Level(self.level) if self.level in set(Level) else None,
            category=Category(self.category) if self.category in set(Category) else None,
            since=_midnight(_date(self.date_from), zone),
            until=_midnight(until + timedelta(days=1), zone) if until else None,
            trace_id=self.trace if self.trace and TRACE_ID.fullmatch(self.trace) else None,
            actions=(
                SUBJECT_ACTIONS[Subject(self.subject)]
                if self.subject in set(Subject)
                else frozenset()
            ),
        )


def _filter_values(narrow: AuditFilter, zone: ZoneInfo) -> dict[str, str]:
    """Return the query parameters that select ``narrow``, empty where nothing is selected.

    Built from the checked filter, never from what was typed, so a link or a redirect made
    from it carries no value the page would not accept.
    """
    date_to = narrow.until.astimezone(zone).date() - timedelta(days=1) if narrow.until else None
    return {
        "level": narrow.min_level.value if narrow.min_level else "",
        "category": narrow.category.value if narrow.category else "",
        "group": narrow.group or "",
        "problems": "1" if narrow.problems_only else "",
        "booking": str(narrow.booking_id) if narrow.booking_id else "",
        "from": narrow.since.astimezone(zone).date().isoformat() if narrow.since else "",
        "to": date_to.isoformat() if date_to else "",
        "trace": narrow.trace_id or "",
        "source": narrow.source.value if narrow.source else "",
        "subject": subject.value if (subject := _subject_of(narrow)) else "",
    }


def _filter_query(values: dict[str, str]) -> str:
    """Return the selected filter ``values`` as a query string."""
    return urlencode({key: value for key, value in values.items() if value})


def _filter_view(
    narrow: AuditFilter, in_scope: list[GroupSummary], zone: ZoneInfo, _: BoundGettext
) -> FilterView:
    """Describe the filter form with what ``narrow`` selected."""
    values = _filter_values(narrow, zone)
    return FilterView(
        levels=tuple(Option(level.value, _(LEVEL_LABELS[level])) for level in Level),
        level=values["level"],
        categories=tuple(Option(c.value, _(CATEGORY_LABELS[c])) for c in Category),
        category=values["category"],
        groups=tuple(Option(g.group.slug, f"{g.group.name} ({g.group.slug})") for g in in_scope),
        group=values["group"],
        problems=narrow.problems_only,
        booking=values["booking"],
        date_from=values["from"],
        date_to=values["to"],
        trace=values["trace"],
        subjects=tuple(Option(s.value, _(SUBJECT_LABELS[s])) for s in Subject),
        subject=values["subject"],
        active=narrow != AuditFilter(),
        query=_filter_query(values),
    )


def audit_views(
    request: Request, locale: RequestLocale, principal: Principal, entries: list[AuditEntry]
) -> list[AuditView]:
    """Translate audit entries for ``_audit_table.html`` (the log and a staff member's page)."""
    _ = locale.gettext
    return [
        AuditView(
            admin_moment(request, locale, e.at),
            rfc3339(e.at),
            _actor_label(entry, _),
            _action_label(e.action, _),
            _(OUTCOME_LABELS[e.outcome]),
            " / ".join(t for t in (e.organisation, e.group) if t) or "–",
            OUTCOME_TONES[e.outcome],
            _detail_label(e.detail, _),
            _reason_label(e.action, e.reason, _),
            e.reason,
            e.booking_id,
            _booking_url(principal, entry),
            f"/admin/audit?trace={e.trace_id}" if e.trace_id else None,
            e.message,
        )
        for entry in entries
        for e in (entry.event,)
    ]


async def _diagnostics_view(
    request: Request, locale: RequestLocale, context: AdminContext
) -> DiagnosticsView | None:
    """Describe diagnostic mode for the superuser; ``None`` for everyone else."""
    if not can_function(context.principal)(Permission.DIAGNOSTICS_MANAGE):
        return None
    service: DiagnosticsService = request.app.state.diagnostics_service
    groups = await admin_service(request).groups(context.principal, Permission.GROUP_VIEW)
    organisations = sorted({(g.organisation_slug, g.organisation_name) for g in groups})
    targets = [Option(f"org:{slug}", f"{name} ({slug})") for slug, name in organisations] + [
        Option(f"group:{g.group.slug}", f"{g.organisation_name} / {g.group.name}") for g in groups
    ]
    labels = {option.value: option.label for option in targets}
    active = []
    for mode in await service.active():
        value = f"group:{mode.group}" if mode.group else f"org:{mode.organisation}"
        active.append((labels.get(value, value), value, admin_moment(request, locale, mode.until)))
    return DiagnosticsView(tuple(active), tuple(targets))


def _target(value: str, groups: list[GroupSummary]) -> tuple[str, str | None] | None:
    """Turn ``group:<slug>`` or ``org:<slug>`` into (organisation, group); else ``None``."""
    kind, _sep, slug = value.partition(":")
    for summary in groups:
        if kind == "group" and summary.group.slug == slug:
            return summary.organisation_slug, slug
        if kind == "org" and summary.organisation_slug == slug:
            return slug, None
    return None


async def _switch(
    request: Request, locale: RequestLocale, context: AdminContext, on: bool
) -> Response:
    """Switch diagnostic mode for the posted target; an unknown target changes nothing."""
    form = await read_form(request, locale)
    groups = await admin_service(request).groups(context.principal, Permission.GROUP_VIEW)
    target = _target(form.text("target"), groups)
    if target is None:
        return redirect_done("/admin/audit", "unchanged", anchor="diagnostics")
    service: DiagnosticsService = request.app.state.diagnostics_service
    try:
        if on:
            await service.switch_on(context.principal, *target)
        else:
            await service.switch_off(context.principal, *target)
    except DomainError as error:
        raise_refusal(error)
        return redirect_done("/admin/audit", "unchanged", anchor="diagnostics")
    done = "diagnostics_on" if on else "diagnostics_off"
    return redirect_done("/admin/audit", done, anchor="diagnostics")


ManageDiagnostics = Annotated[
    AdminContext, Depends(RequirePermission(Permission.DIAGNOSTICS_MANAGE, fresh=True))
]


@router.post("/audit/diagnostics", response_model=None)
async def diagnostics_on(
    request: Request, locale: Locale, _: SameOrigin, context: ManageDiagnostics
) -> Response:
    """Switch diagnostic mode on for one group or organisation (ADR 0040, part 4)."""
    return await _switch(request, locale, context, on=True)


@router.post("/audit/diagnostics/off", response_model=None)
async def diagnostics_off(
    request: Request, locale: Locale, _: SameOrigin, context: ManageDiagnostics
) -> Response:
    """Switch diagnostic mode off for one group or organisation."""
    return await _switch(request, locale, context, on=False)


@router.get("/audit", response_class=HTMLResponse)
async def audit(
    request: Request,
    locale: Locale,
    context: Annotated[AdminContext, Depends(RequirePermission(Permission.AUDIT_VIEW))],
    query: Annotated[AuditQuery, Depends()],
) -> HTMLResponse:
    """Show the newest audit events and system events in scope, optionally filtered.

    A refused export sends the admin back here with why (``refused_message``).
    """
    service = admin_service(request)
    zone = ZoneInfo(settings_for(request).admin_timezone)
    in_scope = await service.groups(context.principal, Permission.AUDIT_VIEW)
    narrow = query.narrow({g.group.slug for g in in_scope}, zone)
    events = await service.audit_log(context.principal, narrow, AUDIT_LOG_LIMIT)
    return _page(
        request,
        locale,
        "admin/audit.html",
        context.principal,
        {
            "events": audit_views(request, locale, context.principal, events),
            "limit": AUDIT_LOG_LIMIT,
            "filters": _filter_view(narrow, in_scope, zone, locale.gettext),
            "export_error": refused_message(request, EXPORT_REFUSALS, locale.gettext),
            "diagnostics": await _diagnostics_view(request, locale, context),
            "done": done_message(request, locale.gettext),
        },
    )


@router.get("/audit/export.csv", response_model=None)
async def export(
    request: Request,
    _: SameOrigin,
    context: Annotated[AdminContext, Depends(RequirePermission(Permission.AUDIT_EXPORT))],
    query: Annotated[AuditQuery, Depends()],
) -> Response:
    """Download exactly the current filter as CSV (ADR 0040, part 3); the export is audited.

    Because opening it writes an audit event, a request another site makes is refused
    (``SameOrigin``, ASVS V3.5.3): a link on another site cannot make a signed-in admin's
    browser export.
    """
    service = admin_service(request)
    settings = settings_for(request)
    zone = ZoneInfo(settings.admin_timezone)
    in_scope = await service.groups(context.principal, Permission.AUDIT_EXPORT)
    narrow = query.narrow({g.group.slug for g in in_scope}, zone)
    limits = ExportLimits(settings.audit_export_max_rows, settings.audit_export_max_days)
    try:
        document, _rows = await service.export_audit(
            context.principal, narrow, settings.event_envelope, limits
        )
    except ExportRefused as refused:
        back = _filter_query(_filter_values(narrow, zone))
        return redirect_refused(f"/admin/audit?{back}" if back else "/admin/audit", refused.code)
    clock: Clock = request.app.state.clock
    name = f"audit-{clock.now():%Y%m%dt%H%M%S}z.csv"
    return Response(
        document.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "content-disposition": f'attachment; filename="{name}"',
            "cache-control": "no-store",
        },
    )
