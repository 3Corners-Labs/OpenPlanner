"""SQL implementation of the domain's ``UnitOfWork`` and ``Transaction`` ports.

``locked()`` starts the transaction with ``BEGIN IMMEDIATE``: SQLite takes the write lock up
front, so the capacity check and the insert of a booking can never interleave with another
writer. ``read()`` uses a deferred ``BEGIN``; in WAL mode readers never wait for writers.

On PostgreSQL (ADR 0143) ``locked()`` takes one advisory lock for the transaction, so writers stay
serialised database-wide, whatever process or host they run on, and every select-then-insert
pre-check keeps working. ``read()`` is ``REPEATABLE READ`` and read-only there: one snapshot for the
request, as SQLite gives it.

All mapping between rows and domain objects lives in this module.
"""

import json
import secrets
from collections.abc import AsyncIterator, Callable, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from datetime import date, datetime
from time import perf_counter
from typing import Any

import structlog
from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    case,
    delete,
    func,
    insert,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from sqlalchemy.orm import aliased

from app.adapters.crypto import SecretBox
from app.adapters.db import tenant_lock  # noqa: F401 - installs the second lock (ADR 0138)
from app.adapters.db.admin_sessions import AdminSessionQueries
from app.adapters.db.agenda_queries import AgendaQueries, acceptance_from_row
from app.adapters.db.alert_targets import AlertTargetQueries
from app.adapters.db.api_clients import ApiClientQueries
from app.adapters.db.call_messages import CallMessageQueries
from app.adapters.db.call_status_rows import call_status_of
from app.adapters.db.capacity_pools import CapacityPoolQueries
from app.adapters.db.certificate import CertificateQueries
from app.adapters.db.change_requests import ChangeRequestQueries
from app.adapters.db.closure_rows import closure_from_row
from app.adapters.db.configuration_document import ConfigurationDocumentQueries
from app.adapters.db.contact_center_objects import ContactCenterObjectQueries
from app.adapters.db.contact_center_rows import (
    has_task,
    legacy_group_columns,
    routing_of,
    save_routing,
    task_columns,
    task_of,
    without_task,
)
from app.adapters.db.contact_json import contacts_block, contacts_json
from app.adapters.db.db_load import LoadQueries
from app.adapters.db.engine import BEGIN_MODE_OPTION, LOCK_WAIT_INFO
from app.adapters.db.form_fields import FormFieldQueries, answers_from_json, answers_json
from app.adapters.db.health import HealthQueries
from app.adapters.db.held_changes import HeldChangeQueries
from app.adapters.db.identity_providers import IdentityProviderQueries
from app.adapters.db.images import ImageQueries, page_image
from app.adapters.db.instruction import InstructionQueries
from app.adapters.db.legacy_slot import legacy_slot
from app.adapters.db.log_destinations import LogDestinationQueries
from app.adapters.db.mail_domain import MailDomainQueries
from app.adapters.db.maintenance_state import MaintenanceQueries
from app.adapters.db.models import (
    ApiClientGroupRow,
    ApiClientRow,
    AuditEventRow,
    BookingEventRow,
    BookingRow,
    CallStatusRow,
    ChannelSettingsRow,
    ClosureNoticeRow,
    ClosureRow,
    DiagnosticModeRow,
    GlobalTextRow,
    GroupContactCenterRow,
    GroupContactsRow,
    GroupHolidayCalendarRow,
    GroupHolidayOpenDayRow,
    GroupRow,
    GroupTextRow,
    HolidayCalendarRow,
    HolidayRow,
    IntegrationCredentialRow,
    IntegrationReportRow,
    JobRow,
    LanguageRow,
    OrganisationContactsRow,
    OrganisationFontRow,
    OrganisationHolidayCalendarRow,
    OrganisationLogoRow,
    OrganisationOriginRow,
    OrganisationRow,
    OrganisationTextRow,
    ParticipantLinkBookingRow,
    ReminderRuleRow,
    ScheduleOverrideRow,
    ScheduleRuleRow,
    ServiceRequestRow,
    ShortfallAcceptanceRow,
    ShortfallWatchRow,
    SlotRow,
    StaffRow,
    WebhookEventRow,
    WorkItemRow,
)
from app.adapters.db.overview_layouts import OverviewLayoutQueries
from app.adapters.db.own_certificate import OwnCertificateQueries
from app.adapters.db.participant_links import ParticipantLinkQueries
from app.adapters.db.platform_settings import PlatformSettingsQueries
from app.adapters.db.pool_staffing import PoolStaffingQueries
from app.adapters.db.proposals import ProposalQueries, places_taken
from app.adapters.db.public_address import PublicAddressQueries
from app.adapters.db.record_names import (
    channel_secret_name,
    organisation_records,
    organisation_reports,
)
from app.adapters.db.report_digest import ReportDigestQueries
from app.adapters.db.retention import RetentionQueries
from app.adapters.db.roles import RoleQueries
from app.adapters.db.rollup import RollupQueries
from app.adapters.db.routing_json import (
    choice_from_columns,
    choice_json,
    routing_from_json,
    routing_json,
    subjects_column,
)
from app.adapters.db.scenarios import ScenarioQueries
from app.adapters.db.schedule_rules import override_from_row, rule_from_row
from app.adapters.db.scope import scope_filter
from app.adapters.db.secret_sightings import SecretSightingQueries
from app.adapters.db.service_flows import ServiceFlowQueries
from app.adapters.db.service_requests import ServiceRequestQueries
from app.adapters.db.skills import SkillQueries
from app.adapters.db.staff import StaffQueries
from app.adapters.db.updates import UpdateQueries
from app.adapters.db.usage import UsageQueries
from app.adapters.db.usage_pools import UsagePoolQueries
from app.adapters.db.usage_reports import UsageReportQueries
from app.adapters.db.usage_rollup import UsageRollupQueries
from app.adapters.db.usage_slots import UsageSlotQueries
from app.adapters.db.usage_staff import UsageStaffQueries
from app.adapters.db.wallboard_links import WallboardLinkQueries
from app.adapters.db.write_lock import (
    apply_limits,
    is_lock_timeout,
    is_postgresql,
    take_write_lock,
)
from app.domain.agenda import ShortfallAcceptance
from app.domain.agent_term import TERM_KEYS
from app.domain.audit import (
    PROBLEMS,
    AuditEntry,
    AuditEvent,
    AuditFilter,
    Category,
    Level,
    Outcome,
    Source,
    at_least,
)
from app.domain.authorization import Scope
from app.domain.auto_rebooking import ShortfallWatch
from app.domain.booking import (
    APPOINTMENTS,
    HOLDS_PLACE,
    IN_AGENDA,
    Booking,
    BookingKind,
    BookingStatus,
    ChangeReason,
    Claim,
    Contact,
    MeetingRef,
    Slot,
    SlotUsage,
    TrialCall,
)
from app.domain.branding import Branding, FontFile, FontRef, FontRole, Logo, LogoRef
from app.domain.call_page import OtherWayOffer
from app.domain.calls import (
    BookingEvent,
    BookingOverview,
    CallStatus,
    EventKind,
    new_status,
)
from app.domain.channel_settings import (
    ChannelConfig,
    ChannelSettings,
    SmsProvider,
    SmsSettings,
    SmtpSecurity,
    SmtpSettings,
)
from app.domain.channels import ChannelKind, ReminderRule
from app.domain.checks import CheckArea, CheckStatus, Finding, GroupCheck
from app.domain.closure import Closure
from app.domain.contact_center import ContactCenterKind, ContactCenterTaskRef, TaskKind
from app.domain.contacts import ContactBlock
from app.domain.db_load import RECORDER
from app.domain.diagnostic_mode import DiagnosticMode
from app.domain.direct_queue import DirectCall
from app.domain.embedding import AllowedOrigins
from app.domain.errors import DomainError, ErrorCode
from app.domain.flow_resolution import FlowRef
from app.domain.holidays import GroupHolidays, Holiday, HolidayCalendar, HolidaySource
from app.domain.job_plan import (
    OUTLIVES_PURGE,
    JobCounts,
    JobStatus,
    JobSummary,
    JobType,
    PlannedJob,
    QueueCounts,
    stored_job_values,
)
from app.domain.languages import Language
from app.domain.new_bookings import NewBooking
from app.domain.participant_links import new_public_ref
from app.domain.ports import EventSink
from app.domain.privacy import PURGED_FIELDS, REQUEST_DERIVED_FIELDS
from app.domain.routing import GroupRouting
from app.domain.scheduling import (
    DispatchFallback,
    DispatchKind,
    Group,
    GroupSummary,
    JoinClient,
    Offer,
    Organisation,
    PhoneMode,
    ScheduleOverride,
    ScheduleRule,
)
from app.domain.staff import StaffStatus
from app.domain.tasks import ActiveJob, ActiveJobs, JobState
from app.domain.theme import HeaderStyle, Theme
from app.domain.usage import UsageFact
from app.domain.usage_log import fact_fields
from app.domain.worker_check import WorkerHeartbeat

log = structlog.get_logger()

_PENDING = "pending"
_RUNNING = "running"
_DONE = "done"
_HOLDS_PLACE = sorted(status.value for status in HOLDS_PLACE)


def _check_name(group_id: int) -> str:
    """Return the integration report name of a group's latest check."""
    return f"group-check:{group_id}"


HEARTBEAT_NAME = "worker-heartbeat"


"""Integration report name of the worker's heartbeat row (ADR 0068)."""


def _organisation(row: OrganisationRow) -> Organisation:
    """Map an organisation row, with its branding, to the domain."""
    logo = (
        LogoRef(row.logo_media_type, row.logo_digest)
        if row.logo_media_type and row.logo_digest
        else None
    )
    fonts = tuple(
        FontRef(FontRole(role), digest) for role, digest in json.loads(row.font_digests).items()
    )
    branding = Branding(
        row.display_name,
        row.accent_color,
        logo,
        Theme(tuple(sorted(json.loads(row.theme_tokens).items()))),
        HeaderStyle(row.header_style),
        fonts,
    )
    return Organisation(
        row.id, row.name, row.slug, row.default_locale, branding, row.idp_key or row.slug
    )


def _group(row: GroupRow, center: GroupContactCenterRow | None) -> Group:
    """Map a group row and its contact-center routing row to the domain."""
    return Group(
        id=row.id,
        organisation_id=row.organisation_id,
        name=row.name,
        slug=row.slug,
        timezone=row.timezone,
        slot_minutes=row.slot_minutes,
        min_notice_minutes=row.min_notice_minutes,
        horizon_days=row.horizon_days,
        phone_mode=PhoneMode(row.phone_mode),
        video_host_email=row.video_host_email,
        contact_center=routing_of(row, center),
        not_picked_up_minutes=row.not_picked_up_minutes,
        direct_call_max_concurrent=row.direct_call_max_concurrent,
        dispatch_lead_minutes=row.dispatch_lead_minutes,
        dispatch_kind=DispatchKind(row.dispatch_kind),
        participant_change_lead_minutes=row.participant_change_lead_minutes,
        planner_change_min_lead_minutes=row.planner_change_min_lead_minutes,
        trial_call_enabled=row.trial_call_enabled,
        trial_call_minutes=row.trial_call_minutes,
        trial_calls_per_booking=row.trial_calls_per_booking,
        join_client=JoinClient(row.join_client),
        embedded_call_webex_option=(
            OtherWayOffer(row.embedded_call_webex_option)
            if row.embedded_call_webex_option
            else None
        ),
        embedding_enabled=row.embedding_enabled,
        queue_visible_from_minutes=row.queue_visible_from_minutes,
        queue_free_pick_allowed=row.queue_free_pick_allowed,
        max_bookings_per_email=row.max_bookings_per_email,
        reschedule_auto_send=row.reschedule_auto_send,
        reschedule_auto_delay_minutes=row.reschedule_auto_delay_minutes,
        reschedule_auto_max_bookings=row.reschedule_auto_max_bookings,
        calendar_invite_address=row.calendar_invite_address,
        dispatch_fallback=DispatchFallback(row.dispatch_fallback),
        fallback_space_room_id=row.fallback_space_room_id,
        fallback_active_since=row.fallback_active_since,
        idp_key=row.idp_key or row.slug,
        archived_at=row.archived_at,
        routing=routing_from_json(row.routing),
    )


def _calendar(row: HolidayCalendarRow) -> HolidayCalendar:
    """Map a holiday calendar row."""
    return HolidayCalendar(row.id, row.slug, row.name)


def _holiday(row: HolidayRow) -> Holiday:
    """Map a holiday row."""
    return Holiday(row.calendar_id, row.day, row.name, id=row.id)


def _rule_columns(rule: ScheduleRule) -> dict[str, Any]:
    """Return the stored columns of a weekly rule (without its id and group)."""
    return {
        "weekday": rule.weekday,
        "opens": rule.window.opens,
        "closes": rule.window.closes,
        "capacity": rule.window.capacity,
        "label": rule.window.label,
        "offer": rule.window.offer.value,
        "subjects": subjects_column(rule.window.subjects),
        "valid_from": rule.valid_from,
        "valid_to": rule.valid_to,
    }


def _override_columns(override: ScheduleOverride) -> dict[str, Any]:
    """Return the stored columns of an exception; no window means a closed day."""
    window = override.window
    return {
        "day": override.day,
        "opens": window.opens if window else None,
        "closes": window.closes if window else None,
        "capacity": window.capacity if window else None,
        "label": window.label if window else None,
        "offer": window.offer.value if window else Offer.SCHEDULED.value,
        "subjects": subjects_column(window.subjects) if window else None,
    }


def _group_columns(group: Group) -> dict[str, Any]:
    """Return the stored columns of a group's settings."""
    return {
        "name": group.name,
        "timezone": group.timezone,
        "slot_minutes": group.slot_minutes,
        "min_notice_minutes": group.min_notice_minutes,
        "horizon_days": group.horizon_days,
        "phone_mode": group.phone_mode.value,
        "video_host_email": group.video_host_email,
        **legacy_group_columns(group.contact_center),
        "not_picked_up_minutes": group.not_picked_up_minutes,
        "direct_call_max_concurrent": group.direct_call_max_concurrent,
        "dispatch_lead_minutes": group.dispatch_lead_minutes,
        "dispatch_kind": group.dispatch_kind.value,
        "participant_change_lead_minutes": group.participant_change_lead_minutes,
        "planner_change_min_lead_minutes": group.planner_change_min_lead_minutes,
        "trial_call_enabled": group.trial_call_enabled,
        "trial_call_minutes": group.trial_call_minutes,
        "trial_calls_per_booking": group.trial_calls_per_booking,
        "join_client": group.join_client.value,
        "embedded_call_webex_option": (
            group.embedded_call_webex_option.value if group.embedded_call_webex_option else None
        ),
        "embedding_enabled": group.embedding_enabled,
        "queue_visible_from_minutes": group.queue_visible_from_minutes,
        "queue_free_pick_allowed": group.queue_free_pick_allowed,
        "max_bookings_per_email": group.max_bookings_per_email,
        "reschedule_auto_send": group.reschedule_auto_send,
        "reschedule_auto_delay_minutes": group.reschedule_auto_delay_minutes,
        "reschedule_auto_max_bookings": group.reschedule_auto_max_bookings,
        "calendar_invite_address": group.calendar_invite_address,
        "dispatch_fallback": group.dispatch_fallback.value,
        "fallback_space_room_id": group.fallback_space_room_id,
        "idp_key": group.idp_key,
        "archived_at": group.archived_at,
    }


def _booking(row: BookingRow, slot: SlotRow) -> Booking:
    """Map a booking row and its slot; a purged booking has no contact."""
    contact = (
        Contact(
            first_name=row.first_name,
            last_name=row.last_name or "",
            email=row.email,
            phone=row.phone,
            answers=answers_from_json(row.form_answers),
        )
        if row.first_name is not None and row.email is not None
        else None
    )
    return Booking(
        id=row.id,
        group_id=row.group_id,
        slot_id=row.slot_id,
        start=slot.start,
        end=slot.end,
        status=BookingStatus(row.status),
        contact=contact,
        locale=row.locale,
        token_hash=row.management_token_hash,
        created_at=row.created_at,
        token_salt=row.management_token_salt,
        public_ref=row.public_ref,
        consents=frozenset(ChannelKind(c) for c in row.consents.split(",") if c),
        cancelled_at=row.cancelled_at,
        rescheduled_from_id=row.rescheduled_from_id,
        meeting=MeetingRef(row.video_room_id, row.guest_join_url) if row.video_room_id else None,
        trial=TrialCall(
            MeetingRef(row.trial_room_id, row.trial_join_url),
            row.trial_expires_at,
            row.trial_host_email,
        )
        if row.trial_room_id and row.trial_expires_at
        else None,
        trial_count=row.trial_count,
        video_connection=row.video_connection,
        contact_center_task=task_of(row),
        attempted_task_kind=(
            TaskKind(row.contact_center_attempt_kind) if row.contact_center_attempt_kind else None
        ),
        kind=BookingKind(slot.kind),
        closure_id=row.closure_id,
        change_reason=ChangeReason(row.change_reason) if row.change_reason else None,
        rebook_by=row.rebook_by,
        rebook_requested_at=row.rebook_requested_at,
        confirm_by=row.confirm_by,
        confirmed_at=row.confirmed_at,
        claim=Claim(row.claimed_at, row.claimed_by)
        if row.claimed_at is not None and row.claimed_by is not None
        else None,
        routing=choice_from_columns(row.subject_code, row.routing_answers),
        flow=FlowRef(row.flow_id, row.flow_revision)
        if row.flow_id is not None and row.flow_revision is not None
        else None,
        guest_minted_at=row.guest_minted_at,
        calendar_origin_id=row.calendar_origin_id,
        calendar_sequence=row.calendar_sequence,
    )


def _contacts_column(block: ContactBlock | None) -> str | None:
    """Return the ``contacts`` column of a closure: the block as JSON, or NULL."""
    return contacts_json(block) if block else None


def _channel_config(channel: ChannelKind, settings: str) -> ChannelConfig:
    """Map the JSON of a channel settings row back to the domain (validating it again)."""
    values = json.loads(settings)
    if channel is ChannelKind.EMAIL:
        return SmtpSettings(**{**values, "security": SmtpSecurity(values["security"])})
    return SmsSettings(**{**values, "provider": SmsProvider(values["provider"])})


class SqlTransaction(
    AdminSessionQueries,
    AgendaQueries,
    ProposalQueries,
    ChangeRequestQueries,
    SkillQueries,
    UsagePoolQueries,
    PoolStaffingQueries,
    CapacityPoolQueries,
    ServiceFlowQueries,
    ServiceRequestQueries,
    AlertTargetQueries,
    HeldChangeQueries,
    ConfigurationDocumentQueries,
    HealthQueries,
    OverviewLayoutQueries,
    ParticipantLinkQueries,
    ApiClientQueries,
    IdentityProviderQueries,
    LogDestinationQueries,
    UpdateQueries,
    RetentionQueries,
    RollupQueries,
    UsageQueries,
    UsageRollupQueries,
    UsageStaffQueries,
    UsageSlotQueries,
    UsageReportQueries,
    ReportDigestQueries,
    WallboardLinkQueries,
    StaffQueries,
    MaintenanceQueries,
    RoleQueries,
    ImageQueries,
    InstructionQueries,
    ScenarioQueries,
    PlatformSettingsQueries,
    FormFieldQueries,
    CertificateQueries,
    PublicAddressQueries,
    MailDomainQueries,
    SecretSightingQueries,
    LoadQueries,
    CallMessageQueries,
    OwnCertificateQueries,
    ContactCenterObjectQueries,
):
    """``Transaction`` on an ``AsyncSession`` whose transaction is already open.

    The machine API's queries come from ``ApiClientQueries`` (ADR 0023), those of updates
    from ``UpdateQueries`` (ADR 0029), those of the retention overview from
    ``RetentionQueries`` (ADR 0039), the staff directory from ``StaffQueries`` (ADR 0046),
    the maintenance switch from ``MaintenanceQueries`` (ADR 0038), custom roles from
    ``RoleQueries`` (ADR 0039), closure images and scenarios from ``ImageQueries`` and
    ``ScenarioQueries`` (ADR 0037), portal settings from ``PlatformSettingsQueries``
    (ADR 0042), the certificate check from ``CertificateQueries`` (ADR 0064), the organisation
    identity providers from ``IdentityProviderQueries`` (ADR 0083), the log destinations from
    ``LogDestinationQueries`` (ADR 0085), the admin sessions from ``AdminSessionQueries``
    (ADR 0098), the own overview layouts from ``OverviewLayoutQueries`` (ADR 0096).

    Args:
        session: The open session.
        box: Seals and opens channel secrets; ``None`` when no settings key is configured.
        usage_enabled: Whether usage facts are written (``reporting_enabled``, read live).
    """

    def __init__(
        self,
        session: AsyncSession,
        box: SecretBox | None = None,
        usage_enabled: Callable[[], bool] = lambda: True,
    ) -> None:
        """Wrap ``session``; ``usage_enabled`` tells whether usage facts are written."""
        self._session = session
        self._box = box
        self._usage_enabled = usage_enabled
        self.written_events: list[AuditEvent] = []
        """Audit events added in this transaction, for the post-commit emit (ADR 0034)."""
        self.written_usage: list[UsageFact] = []
        """Usage facts written in this transaction, for the post-commit log line (ADR 0117)."""

    async def list_groups(self, scope: Scope, *, archived: bool = False) -> list[GroupSummary]:
        """Return the groups inside ``scope``, ordered by organisation and name.

        The groups in use, or with ``archived`` the archived ones (ADR 0084).
        """
        archive_filter = (
            GroupRow.archived_at.is_not(None) if archived else GroupRow.archived_at.is_(None)
        )
        rows = await self._session.execute(
            select(GroupRow, OrganisationRow, GroupContactCenterRow)
            .join(OrganisationRow, OrganisationRow.id == GroupRow.organisation_id)
            .outerjoin(GroupContactCenterRow, GroupContactCenterRow.group_id == GroupRow.id)
            .where(scope_filter(scope, OrganisationRow.slug, GroupRow.slug), archive_filter)
            .order_by(OrganisationRow.name, GroupRow.name)
        )
        return [
            GroupSummary(_group(group, center), org.slug, org.name) for group, org, center in rows
        ]

    async def get_group_summary(self, slug: str) -> GroupSummary | None:
        """Return one group with its organisation, for an authorisation decision."""
        found = (
            await self._session.execute(
                select(GroupRow, OrganisationRow, GroupContactCenterRow)
                .join(OrganisationRow, OrganisationRow.id == GroupRow.organisation_id)
                .outerjoin(GroupContactCenterRow, GroupContactCenterRow.group_id == GroupRow.id)
                .where(GroupRow.slug == slug)
            )
        ).one_or_none()
        if found is None:
            return None
        group, organisation, center = found
        return GroupSummary(_group(group, center), organisation.slug, organisation.name)

    async def add_audit_event(self, event: AuditEvent) -> None:
        """Store an audit event."""
        self._session.add(
            AuditEventRow(
                at=event.at,
                actor=event.actor[:255],
                action=event.action[:64],
                outcome=event.outcome.value,
                reason=event.reason[:64],
                organisation=event.organisation,
                group=event.group,
                detail=event.detail[:255],
                source=event.source.value,
                booking_id=event.booking_id,
                event_id=event.event_id,
                level=event.log_level.value,
                category=event.event_category.value,
                trace_id=event.trace_id[:32],
                service=event.service[:16],
                message=event.message[:300],
                actor_role=event.actor_role[:64],
            )
        )
        await self._session.flush()
        self.written_events.append(event)

    async def list_audit_events(
        self, scope: Scope, limit: int = 100, narrow: AuditFilter | None = None
    ) -> list[AuditEntry]:
        """Return the newest audit events inside ``scope``, narrowed by ``narrow`` (ADR 0031)."""
        query = (
            select(AuditEventRow, StaffRow.display_name, StaffRow.status)
            .outerjoin(StaffRow, StaffRow.subject == AuditEventRow.actor)
            .where(scope_filter(scope, AuditEventRow.organisation, AuditEventRow.group))
        )
        narrow = narrow or AuditFilter()
        if narrow.source is not None:
            query = query.where(AuditEventRow.source == narrow.source.value)
        if narrow.problems_only:
            query = query.where(AuditEventRow.outcome.in_(sorted(o.value for o in PROBLEMS)))
        if narrow.group is not None:
            query = query.where(AuditEventRow.group == narrow.group)
        if narrow.booking_id is not None:
            query = query.where(AuditEventRow.booking_id == narrow.booking_id)
        if narrow.actor is not None:
            query = query.where(AuditEventRow.actor == narrow.actor)
        if narrow.min_level is not None:
            levels = sorted(level.value for level in at_least(narrow.min_level))
            query = query.where(AuditEventRow.level.in_(levels))
        if narrow.category is not None:
            query = query.where(AuditEventRow.category == narrow.category.value)
        if narrow.since is not None:
            query = query.where(AuditEventRow.at >= narrow.since)
        if narrow.until is not None:
            query = query.where(AuditEventRow.at < narrow.until)
        if narrow.trace_id is not None:
            query = query.where(AuditEventRow.trace_id == narrow.trace_id)
        if narrow.actions:
            query = query.where(
                or_(
                    *(
                        AuditEventRow.action.startswith(prefix, autoescape=True)
                        for prefix in sorted(narrow.actions)
                    )
                )
            )
        if narrow.action is not None:
            query = query.where(AuditEventRow.action == narrow.action)
        return await self._entries(query, limit)

    async def get_events(self, actions: Sequence[str], limit: int) -> list[AuditEntry]:
        """Return the newest audit events with one of ``actions``, with the actors' names."""
        query = (
            select(AuditEventRow, StaffRow.display_name, StaffRow.status)
            .outerjoin(StaffRow, StaffRow.subject == AuditEventRow.actor)
            .where(AuditEventRow.action.in_(list(actions)))
        )
        return await self._entries(query, limit)

    async def _entries(
        self, query: Select[AuditEventRow, str, str], limit: int
    ) -> list[AuditEntry]:
        """Run an audit query newest first and map the rows with the actors' names."""
        rows = await self._session.execute(
            query.order_by(AuditEventRow.at.desc(), AuditEventRow.id.desc()).limit(limit)
        )
        return [
            AuditEntry(
                AuditEvent(
                    at=row.at,
                    actor=row.actor,
                    action=row.action,
                    outcome=Outcome(row.outcome),
                    reason=row.reason,
                    organisation=row.organisation,
                    group=row.group,
                    detail=row.detail,
                    source=Source(row.source),
                    booking_id=row.booking_id,
                    category=Category(row.category),
                    level=Level(row.level),
                    trace_id=row.trace_id,
                    service=row.service,
                    event_id=row.event_id,
                    message=row.message,
                    actor_role=row.actor_role,
                ),
                name or None,
                status == StaffStatus.ERASED.value,
            )
            for row, name, status in rows
        ]

    async def delete_audit_events(
        self, category: Category, before: datetime, action: str | None = None
    ) -> int:
        """Delete the events of ``category`` older than ``before``; return how many."""
        query = delete(AuditEventRow).where(
            AuditEventRow.category == category.value, AuditEventRow.at < before
        )
        if action is not None:
            query = query.where(AuditEventRow.action == action)
        result = await self._session.execute(query)
        return int(getattr(result, "rowcount", 0) or 0)

    async def active_diagnostic_modes(self, now: datetime) -> list[DiagnosticMode]:
        """Return the diagnostic modes that have not ended at ``now`` (ADR 0040)."""
        rows = await self._session.scalars(
            select(DiagnosticModeRow)
            .where(DiagnosticModeRow.until > now)
            .order_by(DiagnosticModeRow.organisation, DiagnosticModeRow.group)
        )
        return [
            DiagnosticMode(row.organisation, row.group or None, row.until, row.started_by)
            for row in rows
        ]

    async def save_diagnostic_mode(self, mode: DiagnosticMode) -> None:
        """Start ``mode``, replacing any mode for the same target."""
        await self._session.execute(
            sqlite_insert(DiagnosticModeRow)
            .values(
                organisation=mode.organisation,
                group=mode.group or "",
                until=mode.until,
                started_by=mode.started_by[:255],
            )
            .on_conflict_do_update(
                index_elements=["organisation", "group"],
                set_={"until": mode.until, "started_by": mode.started_by[:255]},
            )
        )

    async def end_diagnostic_mode(
        self, organisation: str, group: str | None, now: datetime
    ) -> bool:
        """End the mode of one target; return whether one was active."""
        result = await self._session.execute(
            delete(DiagnosticModeRow).where(
                DiagnosticModeRow.organisation == organisation,
                DiagnosticModeRow.group == (group or ""),
                DiagnosticModeRow.until > now,
            )
        )
        return bool(getattr(result, "rowcount", 0))

    async def end_all_diagnostic_modes(self, now: datetime) -> int:
        """End every active mode (and forget ended ones); return how many were active."""
        active = await self._session.scalar(
            select(func.count()).select_from(DiagnosticModeRow).where(DiagnosticModeRow.until > now)
        )
        await self._session.execute(delete(DiagnosticModeRow))
        return int(active or 0)

    async def get_group(self, slug: str) -> Group | None:
        """Return the group with ``slug``."""
        row = await self._session.scalar(select(GroupRow).where(GroupRow.slug == slug))
        return await self._mapped_group(row) if row else None

    async def get_group_by_id(self, group_id: int) -> Group | None:
        """Return the group with ``group_id``."""
        row = await self._session.get(GroupRow, group_id)
        return await self._mapped_group(row) if row else None

    async def _mapped_group(self, row: GroupRow) -> Group:
        """Map a group row together with its contact-center routing row, if it has one."""
        return _group(row, await self._session.get(GroupContactCenterRow, row.id))

    async def get_schedule(
        self, group_id: int, first_day: date, last_day: date
    ) -> tuple[list[ScheduleRule], list[ScheduleOverride]]:
        """Return all rules of the group and its overrides between the two dates."""
        rules = await self._session.scalars(
            select(ScheduleRuleRow).where(ScheduleRuleRow.group_id == group_id)
        )
        overrides = await self._session.scalars(
            select(ScheduleOverrideRow).where(
                ScheduleOverrideRow.group_id == group_id,
                ScheduleOverrideRow.day.between(first_day, last_day),
            )
        )
        return [rule_from_row(r) for r in rules], [override_from_row(o) for o in overrides]

    async def list_organisations(self, scope: Scope) -> list[Organisation]:
        """Return the organisations inside ``scope`` (organisation scope only), by slug."""
        rows = await self._session.scalars(
            select(OrganisationRow)
            .where(scope_filter(scope, OrganisationRow.slug, None))
            .order_by(OrganisationRow.slug)
        )
        return [_organisation(row) for row in rows]

    async def get_organisation(self, slug: str) -> Organisation | None:
        """Return the organisation with ``slug``."""
        row = await self._session.scalar(
            select(OrganisationRow).where(OrganisationRow.slug == slug)
        )
        return _organisation(row) if row else None

    async def save_group_check(self, check: GroupCheck) -> None:
        """Store a group's latest check as an integration report (``group-check:<id>``)."""
        body = {
            "findings": [
                {"area": f.area.value, "code": f.code, "status": f.status.value, "params": f.params}
                for f in check.findings
            ]
        }
        await self._session.merge(
            IntegrationReportRow(
                name=_check_name(check.group_id), body=json.dumps(body), checked_at=check.checked_at
            )
        )

    async def save_worker_heartbeat(self, heartbeat: WorkerHeartbeat) -> None:
        """Store the worker's heartbeat as an integration report (``worker-heartbeat``)."""
        body = {"version": heartbeat.version, "job_types": list(heartbeat.job_types)}
        await self._session.merge(
            IntegrationReportRow(
                name=HEARTBEAT_NAME, body=json.dumps(body), checked_at=heartbeat.seen_at
            )
        )

    async def get_worker_heartbeat(self) -> WorkerHeartbeat | None:
        """Return the worker's latest heartbeat, if it ever wrote one."""
        row = await self._session.get(IntegrationReportRow, HEARTBEAT_NAME)
        if row is None:
            return None
        body = json.loads(row.body)
        types = body.get("job_types", [])
        return WorkerHeartbeat(
            row.checked_at,
            str(body.get("version", "")),
            tuple(str(t) for t in types) if isinstance(types, list) else (),
        )

    async def get_group_check(self, group_id: int) -> GroupCheck | None:
        """Return a group's latest check; findings with unknown values are left out."""
        row = await self._session.get(IntegrationReportRow, _check_name(group_id))
        if row is None:
            return None
        findings = []
        for item in json.loads(row.body).get("findings", []):
            try:
                findings.append(
                    Finding(
                        CheckArea(item["area"]),
                        str(item["code"]),
                        CheckStatus(item["status"]),
                        tuple((str(k), str(v)) for k, v in item.get("params", [])),
                    )
                )
            except (KeyError, ValueError, TypeError):
                continue  # written by another version; skip rather than fail the page
        return GroupCheck(group_id, row.checked_at, tuple(findings))

    async def get_organisation_by_id(self, organisation_id: int) -> Organisation | None:
        """Return the organisation with ``organisation_id``."""
        row = await self._session.get(OrganisationRow, organisation_id)
        return _organisation(row) if row else None

    async def add_organisation(self, organisation: Organisation) -> Organisation:
        """Insert an organisation with default branding and return it with its ID."""
        row = OrganisationRow(
            name=organisation.name,
            slug=organisation.slug,
            idp_key=organisation.idp_key,
            default_locale=organisation.default_locale,
        )
        self._session.add(row)
        await self._session.flush()
        await self._session.refresh(row)
        return _organisation(row)

    async def count_groups(self, organisation_id: int) -> int:
        """Return how many groups the organisation has, archived ones included."""
        count = await self._session.scalar(
            select(func.count(GroupRow.id)).where(GroupRow.organisation_id == organisation_id)
        )
        return int(count or 0)

    async def count_api_clients(self, organisation_id: int) -> int:
        """Return how many API clients belong to the organisation."""
        count = await self._session.scalar(
            select(func.count(ApiClientRow.id)).where(
                ApiClientRow.organisation_id == organisation_id
            )
        )
        return int(count or 0)

    async def delete_organisation(self, organisation_id: int) -> None:
        """Erase the organisation's row; the schema's cascades take the rest.

        The sealed Webex bot token (ADR 0082 point 9), contact-center connection (ADR 0032
        point 9) and Webex connection (ADR 0131) have no foreign key, nor has the report of the
        organisation's Service App check, so they are deleted here in the same transaction: a
        later organisation with a reused id never inherits them.
        """
        await self._session.execute(
            delete(IntegrationCredentialRow).where(
                IntegrationCredentialRow.name.in_(organisation_records(organisation_id))
            )
        )
        await self._session.execute(
            delete(IntegrationReportRow).where(
                IntegrationReportRow.name.in_(organisation_reports(organisation_id))
            )
        )
        await self._session.execute(
            delete(OrganisationRow).where(OrganisationRow.id == organisation_id)
        )

    async def save_organisation(self, organisation: Organisation) -> None:
        """Store name, default locale and IdP value; slug and branding columns are left alone."""
        await self._session.execute(
            update(OrganisationRow)
            .where(OrganisationRow.id == organisation.id)
            .values(
                name=organisation.name,
                default_locale=organisation.default_locale,
                idp_key=organisation.idp_key,
            )
        )

    async def save_branding(self, organisation_id: int, branding: Branding) -> None:
        """Store name, accent, theme and header style; logo and font columns are left alone."""
        await self._session.execute(
            update(OrganisationRow)
            .where(OrganisationRow.id == organisation_id)
            .values(
                display_name=branding.display_name,
                accent_color=branding.accent_color,
                theme_tokens=json.dumps(dict(branding.theme.values), sort_keys=True),
                header_style=branding.header_style.value,
            )
        )

    async def get_logo(self, organisation_slug: str) -> Logo | None:
        """Return the organisation's logo, if it has one."""
        found = (
            await self._session.execute(
                select(OrganisationRow.logo_media_type, OrganisationLogoRow.data)
                .join(
                    OrganisationLogoRow, OrganisationLogoRow.organisation_id == OrganisationRow.id
                )
                .where(OrganisationRow.slug == organisation_slug)
            )
        ).first()
        if found is None or found[0] is None:
            return None
        return Logo(found[0], found[1])

    async def save_logo(self, organisation_id: int, logo: Logo | None) -> None:
        """Replace or remove the logo and keep its type and digest on the organisation."""
        await self._session.execute(
            delete(OrganisationLogoRow).where(
                OrganisationLogoRow.organisation_id == organisation_id
            )
        )
        if logo is not None:
            self._session.add(OrganisationLogoRow(organisation_id=organisation_id, data=logo.data))
        await self._session.execute(
            update(OrganisationRow)
            .where(OrganisationRow.id == organisation_id)
            .values(
                logo_media_type=logo.media_type if logo else None,
                logo_digest=logo.digest if logo else None,
            )
        )

    async def get_font(self, organisation_slug: str, role: FontRole) -> FontFile | None:
        """Return the organisation's font of ``role``, if it has one."""
        found = await self._session.scalar(
            select(OrganisationFontRow.data)
            .join(OrganisationRow, OrganisationFontRow.organisation_id == OrganisationRow.id)
            .where(OrganisationRow.slug == organisation_slug, OrganisationFontRow.role == role)
        )
        return FontFile(role, found) if found is not None else None

    async def save_font(self, organisation_id: int, role: FontRole, font: FontFile | None) -> None:
        """Replace or remove the font of ``role`` and keep the digests on the organisation."""
        await self._session.execute(
            delete(OrganisationFontRow).where(
                OrganisationFontRow.organisation_id == organisation_id,
                OrganisationFontRow.role == role,
            )
        )
        if font is not None:
            self._session.add(
                OrganisationFontRow(organisation_id=organisation_id, role=role, data=font.data)
            )
        stored = await self._session.scalar(
            select(OrganisationRow.font_digests).where(OrganisationRow.id == organisation_id)
        )
        digests: dict[str, str] = json.loads(stored or "{}")
        if font is None:
            digests.pop(role, None)
        else:
            digests[role] = font.digest
        await self._session.execute(
            update(OrganisationRow)
            .where(OrganisationRow.id == organisation_id)
            .values(font_digests=json.dumps(digests, sort_keys=True))
        )

    async def get_contact_block(self, organisation_id: int) -> ContactBlock | None:
        """Return the organisation's default contact block, if it has one."""
        row = await self._session.get(OrganisationContactsRow, organisation_id)
        return contacts_block(row.body) if row else None

    async def save_contact_block(self, organisation_id: int, block: ContactBlock | None) -> None:
        """Replace or, with ``None``, remove the organisation's default contact block."""
        await self._session.execute(
            delete(OrganisationContactsRow).where(
                OrganisationContactsRow.organisation_id == organisation_id
            )
        )
        if block is not None:
            self._session.add(
                OrganisationContactsRow(organisation_id=organisation_id, body=contacts_json(block))
            )

    async def get_allowed_origins(self, organisation_id: int) -> AllowedOrigins:
        """Return the organisation's allowed origins in the order they were entered."""
        rows = await self._session.scalars(
            select(OrganisationOriginRow.origin)
            .where(OrganisationOriginRow.organisation_id == organisation_id)
            .order_by(OrganisationOriginRow.position)
        )
        return AllowedOrigins(tuple(rows))

    async def save_allowed_origins(self, organisation_id: int, allowed: AllowedOrigins) -> None:
        """Replace the organisation's allowed origins; an empty list removes them all."""
        await self._session.execute(
            delete(OrganisationOriginRow).where(
                OrganisationOriginRow.organisation_id == organisation_id
            )
        )
        self._session.add_all(
            OrganisationOriginRow(organisation_id=organisation_id, origin=origin, position=n)
            for n, origin in enumerate(allowed.origins)
        )

    async def get_group_contact_block(self, group_id: int) -> ContactBlock | None:
        """Return the group's own contact block, if it has one."""
        row = await self._session.get(GroupContactsRow, group_id)
        return contacts_block(row.body) if row else None

    async def save_group_contact_block(self, group_id: int, block: ContactBlock | None) -> None:
        """Replace or, with ``None``, remove the group's own contact block."""
        await self._session.execute(
            delete(GroupContactsRow).where(GroupContactsRow.group_id == group_id)
        )
        if block is not None:
            self._session.add(GroupContactsRow(group_id=group_id, body=contacts_json(block)))

    async def fallback_bookings(self, group_id: int, after: datetime) -> list[Booking]:
        """Return the group's confirmed bookings flagged as fallback, after ``after``, no task."""
        result = await self._session.execute(
            select(BookingRow, SlotRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .join(CallStatusRow, CallStatusRow.booking_id == BookingRow.id)
            .where(
                BookingRow.group_id == group_id,
                BookingRow.status == BookingStatus.CONFIRMED.value,
                without_task(),
                CallStatusRow.fallback.is_(True),
                SlotRow.start > after,
            )
            .order_by(SlotRow.start)
        )
        return [_booking(row, slot) for row, slot in result]

    async def save_group_fallback(self, group_id: int, since: datetime | None) -> None:
        """Store since when the whole group is in fallback, or ``None`` (ADR 0082 point 11)."""
        await self._session.execute(
            update(GroupRow).where(GroupRow.id == group_id).values(fallback_active_since=since)
        )

    async def save_group_routing(self, group_id: int, routing: GroupRouting) -> None:
        """Store the group's routing (ADR 0081); the other settings stay as they are."""
        await self._session.execute(
            update(GroupRow).where(GroupRow.id == group_id).values(routing=routing_json(routing))
        )

    async def add_group(self, group: Group) -> Group:
        """Insert a group and return it with its ID; its IdP value starts as its slug.

        The group gets its legacy pool and default flows in the same transaction (ADR 0121).
        """
        row = GroupRow(
            organisation_id=group.organisation_id,
            slug=group.slug,
            **{**_group_columns(group), "idp_key": group.slug},
        )
        self._session.add(row)
        await self._session.flush()
        await save_routing(self._session, row.id, group.contact_center)
        await self.ensure_default_flows(row.id)
        return replace(_group(row, None), contact_center=group.contact_center)

    async def save_group(self, group: Group) -> None:
        """Store the settings of an existing group; slug and organisation never change."""
        await self._session.execute(
            update(GroupRow).where(GroupRow.id == group.id).values(**_group_columns(group))
        )
        await save_routing(self._session, group.id, group.contact_center)

    async def erasable_groups(self, archived_before: datetime) -> list[Group]:
        """Return the archived groups nothing refers to any more (ADR 0084 step 3).

        The tables with ``ON DELETE RESTRICT`` on ``groups`` decide: a row in any of them keeps
        the group. Bookings leave through the purge job, closures end, API client grants are the
        superuser's to remove. Slots do not count: purge and rollup delete bookings but never
        their slots, and a slot nothing books is no reason to keep the group (``delete_group``
        removes it).
        """
        referenced = [
            select(BookingRow.id).where(BookingRow.group_id == GroupRow.id),
            select(ClosureRow.id).where(ClosureRow.group_id == GroupRow.id),
            select(ShortfallAcceptanceRow.group_id).where(
                ShortfallAcceptanceRow.group_id == GroupRow.id
            ),
            select(ApiClientGroupRow.group_id).where(ApiClientGroupRow.group_id == GroupRow.id),
        ]
        rows = await self._session.scalars(
            select(GroupRow)
            .where(
                GroupRow.archived_at.is_not(None),
                GroupRow.archived_at <= archived_before,
                *(~query.exists() for query in referenced),
            )
            .order_by(GroupRow.archived_at, GroupRow.id)
        )
        return [await self._mapped_group(row) for row in rows]

    async def delete_group(self, group_id: int) -> None:
        """Erase the group's slots and row; the schema's cascades take the rest.

        Only called for a group ``erasable_groups`` returned, so no booking refers to its slots
        (``bookings.slot_id`` is RESTRICT: one that did would fail loudly instead of going).
        """
        await self._session.execute(delete(SlotRow).where(SlotRow.group_id == group_id))
        await self._session.execute(delete(GroupRow).where(GroupRow.id == group_id))

    async def count_future_bookings(self, group_id: int, now: datetime) -> int:
        """Return how many bookings of the group that hold a place start after ``now``."""
        count = await self._session.scalar(
            select(func.count(BookingRow.id))
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .where(
                BookingRow.group_id == group_id,
                BookingRow.status.in_(_HOLDS_PLACE),
                SlotRow.start > now,
            )
        )
        return int(count or 0)

    async def count_meetings_elsewhere(
        self, organisation_id: int, connection: int | None, now: datetime
    ) -> int:
        """Return how many of the organisation's upcoming meetings another connection made."""
        count = await self._session.scalar(
            select(func.count(BookingRow.id))
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .join(GroupRow, GroupRow.id == BookingRow.group_id)
            .where(
                GroupRow.organisation_id == organisation_id,
                BookingRow.status.in_(_HOLDS_PLACE),
                BookingRow.video_room_id.is_not(None) | BookingRow.trial_room_id.is_not(None),
                BookingRow.video_connection.is_distinct_from(connection),
                SlotRow.start > now,
            )
        )
        return int(count or 0)

    async def get_schedule_items(
        self, group_id: int, from_day: date | None = None
    ) -> tuple[list[ScheduleRule], list[ScheduleOverride]]:
        """Return the group's rules and overrides (from ``from_day`` on), each with its id."""
        rules = await self._session.scalars(
            select(ScheduleRuleRow)
            .where(ScheduleRuleRow.group_id == group_id)
            .order_by(ScheduleRuleRow.weekday, ScheduleRuleRow.opens)
        )
        query = select(ScheduleOverrideRow).where(ScheduleOverrideRow.group_id == group_id)
        if from_day is not None:
            query = query.where(ScheduleOverrideRow.day >= from_day)
        overrides = await self._session.scalars(
            query.order_by(ScheduleOverrideRow.day, ScheduleOverrideRow.opens)
        )
        return [rule_from_row(r) for r in rules], [override_from_row(o) for o in overrides]

    async def add_schedule_rule(self, group_id: int, rule: ScheduleRule) -> int:
        """Insert a weekly rule and return its ID; a rule that offers direct calls adds the flow."""
        row = ScheduleRuleRow(group_id=group_id, **_rule_columns(rule))
        self._session.add(row)
        await self._session.flush()
        await self.ensure_default_flows(group_id)
        return row.id

    async def update_schedule_rule(self, group_id: int, rule_id: int, rule: ScheduleRule) -> bool:
        """Replace the group's rule; the group condition keeps other groups' rules out of reach.

        A rule that now offers direct calls adds the group's direct flow (ADR 0121).
        """
        result = await self._session.execute(
            update(ScheduleRuleRow)
            .where(ScheduleRuleRow.id == rule_id, ScheduleRuleRow.group_id == group_id)
            .values(**_rule_columns(rule))
        )
        changed = bool(getattr(result, "rowcount", 0))
        if changed:
            await self.ensure_default_flows(group_id)
        return changed

    async def delete_schedule_rule(self, group_id: int, rule_id: int) -> bool:
        """Delete the group's rule; the group condition keeps other groups' rules out of reach."""
        result = await self._session.execute(
            delete(ScheduleRuleRow).where(
                ScheduleRuleRow.id == rule_id, ScheduleRuleRow.group_id == group_id
            )
        )
        return bool(getattr(result, "rowcount", 0))

    async def add_schedule_override(self, group_id: int, override: ScheduleOverride) -> int:
        """Insert an override (a closed day when it has no window) and return its ID."""
        row = ScheduleOverrideRow(group_id=group_id, **_override_columns(override))
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def update_schedule_override(
        self, group_id: int, override_id: int, override: ScheduleOverride
    ) -> bool:
        """Replace the group's override; the group condition keeps other groups' out of reach."""
        result = await self._session.execute(
            update(ScheduleOverrideRow)
            .where(ScheduleOverrideRow.id == override_id, ScheduleOverrideRow.group_id == group_id)
            .values(**_override_columns(override))
        )
        return bool(getattr(result, "rowcount", 0))

    async def delete_schedule_override(self, group_id: int, override_id: int) -> bool:
        """Delete the group's override; the group condition keeps others out of reach."""
        result = await self._session.execute(
            delete(ScheduleOverrideRow).where(
                ScheduleOverrideRow.id == override_id, ScheduleOverrideRow.group_id == group_id
            )
        )
        return bool(getattr(result, "rowcount", 0))

    async def get_holiday_calendars(self) -> list[HolidayCalendar]:
        """Return every holiday calendar, by name (global reference data, ADR 0025)."""
        rows = await self._session.scalars(
            select(HolidayCalendarRow).order_by(HolidayCalendarRow.name, HolidayCalendarRow.slug)
        )
        return [_calendar(row) for row in rows]

    async def get_holiday_calendar(self, slug: str) -> HolidayCalendar | None:
        """Return the holiday calendar with ``slug``."""
        row = await self._session.scalar(
            select(HolidayCalendarRow).where(HolidayCalendarRow.slug == slug)
        )
        return _calendar(row) if row else None

    async def add_holiday_calendar(self, calendar: HolidayCalendar) -> HolidayCalendar:
        """Insert a calendar and return it with its ID."""
        row = HolidayCalendarRow(slug=calendar.slug, name=calendar.name)
        self._session.add(row)
        await self._session.flush()
        return _calendar(row)

    async def save_holiday_calendar(self, calendar: HolidayCalendar) -> None:
        """Store the calendar's name; the slug never changes."""
        await self._session.execute(
            update(HolidayCalendarRow)
            .where(HolidayCalendarRow.id == calendar.id)
            .values(name=calendar.name)
        )

    async def delete_holiday_calendar(self, calendar_id: int) -> None:
        """Delete the calendar; its holidays go with it (``ON DELETE CASCADE``)."""
        await self._session.execute(
            delete(HolidayCalendarRow).where(HolidayCalendarRow.id == calendar_id)
        )

    async def count_holiday_calendar_users(self, calendar_id: int) -> int:
        """Return how many organisations and groups chose the calendar."""
        organisations = await self._session.scalar(
            select(func.count()).where(OrganisationHolidayCalendarRow.calendar_id == calendar_id)
        )
        groups = await self._session.scalar(
            select(func.count()).where(GroupHolidayCalendarRow.calendar_id == calendar_id)
        )
        return int(organisations or 0) + int(groups or 0)

    async def get_holidays(
        self, calendar_ids: Collection[int], first_day: date, last_day: date
    ) -> list[Holiday]:
        """Return the holidays of the calendars between the two dates, by date."""
        rows = await self._session.scalars(
            select(HolidayRow)
            .where(
                HolidayRow.calendar_id.in_(sorted(calendar_ids)),
                HolidayRow.day.between(first_day, last_day),
            )
            .order_by(HolidayRow.day, HolidayRow.calendar_id)
        )
        return [_holiday(row) for row in rows]

    async def add_holiday(self, holiday: Holiday) -> int:
        """Insert a holiday and return its ID."""
        row = HolidayRow(calendar_id=holiday.calendar_id, day=holiday.day, name=holiday.name)
        self._session.add(row)
        await self._session.flush()
        return row.id

    async def delete_holiday(self, calendar_id: int, holiday_id: int) -> bool:
        """Delete the calendar's holiday; the calendar condition keeps others out of reach."""
        result = await self._session.execute(
            delete(HolidayRow).where(
                HolidayRow.id == holiday_id, HolidayRow.calendar_id == calendar_id
            )
        )
        return bool(getattr(result, "rowcount", 0))

    async def get_organisation_holiday_calendars(self, organisation_id: int) -> frozenset[int]:
        """Return the ids of the calendars the organisation chose."""
        ids = await self._session.scalars(
            select(OrganisationHolidayCalendarRow.calendar_id).where(
                OrganisationHolidayCalendarRow.organisation_id == organisation_id
            )
        )
        return frozenset(ids)

    async def save_organisation_holiday_calendars(
        self, organisation_id: int, calendar_ids: frozenset[int]
    ) -> None:
        """Replace the organisation's calendar choice."""
        await self._session.execute(
            delete(OrganisationHolidayCalendarRow).where(
                OrganisationHolidayCalendarRow.organisation_id == organisation_id
            )
        )
        self._session.add_all(
            OrganisationHolidayCalendarRow(organisation_id=organisation_id, calendar_id=c)
            for c in sorted(calendar_ids)
        )
        await self._session.flush()

    async def get_group_holidays(self, group_id: int) -> GroupHolidays:
        """Return the group's source, own calendars and the holidays it keeps open."""
        source = await self._session.scalar(
            select(GroupRow.holiday_source).where(GroupRow.id == group_id)
        )
        calendar_ids = await self._session.scalars(
            select(GroupHolidayCalendarRow.calendar_id).where(
                GroupHolidayCalendarRow.group_id == group_id
            )
        )
        open_days = await self._session.scalars(
            select(GroupHolidayOpenDayRow.day).where(GroupHolidayOpenDayRow.group_id == group_id)
        )
        return GroupHolidays(
            HolidaySource(source or HolidaySource.INHERIT.value),
            frozenset(calendar_ids),
            frozenset(open_days),
        )

    async def save_group_holidays(self, group_id: int, holidays: GroupHolidays) -> None:
        """Replace the group's holiday choice."""
        await self._session.execute(
            update(GroupRow)
            .where(GroupRow.id == group_id)
            .values(holiday_source=holidays.source.value)
        )
        for table in (GroupHolidayCalendarRow, GroupHolidayOpenDayRow):
            await self._session.execute(delete(table).where(table.group_id == group_id))
        self._session.add_all(
            GroupHolidayCalendarRow(group_id=group_id, calendar_id=c)
            for c in sorted(holidays.calendar_ids)
        )
        self._session.add_all(
            GroupHolidayOpenDayRow(group_id=group_id, day=d) for d in sorted(holidays.open_days)
        )
        await self._session.flush()

    async def save_meeting(
        self, booking_id: int, meeting: MeetingRef, *, connection: int | None
    ) -> None:
        """Store the booking's meeting id, join link and the connection that made it.

        One link; roles follow the account. The connection is the booking's (ADR 0131 point 5).
        """
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(
                video_room_id=meeting.id,
                guest_join_url=meeting.link,
                host_join_url=meeting.link,
                video_connection=connection,
            )
        )

    async def mark_guest_minted(self, booking_id: int, at: datetime) -> None:
        """Remember when a guest was first minted for the booking; a later call changes nothing."""
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id, BookingRow.guest_minted_at.is_(None))
            .values(guest_minted_at=at)
        )

    async def save_trial_call(
        self, booking_id: int, trial: TrialCall, *, connection: int | None
    ) -> None:
        """Store a new trial call and count it; a previous one is replaced.

        The trial's connection is the booking's (ADR 0131 point 5), so it is stored there too.
        """
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(
                trial_room_id=trial.meeting.id,
                trial_join_url=trial.meeting.link,
                video_connection=connection,
                trial_expires_at=trial.expires_at,
                trial_host_email=trial.host_email,
                trial_count=BookingRow.trial_count + 1,
            )
        )

    async def clear_trial_call(self, booking_id: int) -> None:
        """Forget the trial call's meeting and link after the meeting is deleted."""
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(
                trial_room_id=None,
                trial_join_url=None,
                trial_expires_at=None,
                trial_host_email=None,
            )
        )

    async def save_task(self, booking_id: int, task: ContactCenterTaskRef) -> None:
        """Store the booking's contact-center task (the old column too, ADR 0116)."""
        await self._session.execute(
            update(BookingRow).where(BookingRow.id == booking_id).values(**task_columns(task))
        )

    async def attach_task(self, booking_id: int, task: ContactCenterTaskRef) -> bool:
        """Store ``task`` only on a booking without one (``without_task``); whether it was."""
        result = await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id, without_task())
            .values(**task_columns(task))
        )
        return bool(getattr(result, "rowcount", 0) == 1)

    async def save_task_attempt(self, booking_id: int, task_kind: TaskKind | None) -> None:
        """Store the kind a create is tried as, before the answer; ``None`` clears it.

        Only the attempt's own column: the kind of a stored task is written with the task.
        """
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(contact_center_attempt_kind=task_kind.value if task_kind else None)
        )

    async def get_booking_by_meeting(self, meeting_id: str) -> Booking | None:
        """Return the booking whose meeting has ``meeting_id``."""
        return await self._booking_where(BookingRow.video_room_id == meeting_id)

    async def get_booking_by_trial_meeting(self, meeting_id: str) -> Booking | None:
        """Return the booking whose open trial call (ADR 0071) is the meeting ``meeting_id``."""
        return await self._booking_where(BookingRow.trial_room_id == meeting_id)

    async def claim_booking(self, booking_id: int, claim: Claim) -> bool:
        """Record ``claim`` if the booking is confirmed and unclaimed (one conditional UPDATE)."""
        result = await self._session.execute(
            update(BookingRow)
            .where(
                BookingRow.id == booking_id,
                BookingRow.status == BookingStatus.CONFIRMED.value,
                BookingRow.claimed_at.is_(None),
            )
            .values(claimed_at=claim.claimed_at, claimed_by=claim.claimed_by)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def release_claim(self, booking_id: int) -> None:
        """Clear the booking's claim, so it returns to the queue."""
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(claimed_at=None, claimed_by=None)
        )

    async def get_booking_by_task(self, task_id: str, kind: ContactCenterKind) -> Booking | None:
        """Return the booking whose task is ``task_id`` at platform ``kind`` (either column)."""
        return await self._booking_where(has_task(task_id, kind))

    async def _booking_where(self, condition: ColumnElement[bool]) -> Booking | None:
        """Return the one booking matching ``condition``, with its slot."""
        found = (
            await self._session.execute(
                select(BookingRow, SlotRow)
                .join(SlotRow, SlotRow.id == BookingRow.slot_id)
                .where(condition)
                .limit(1)
            )
        ).one_or_none()
        return _booking(*found) if found else None

    async def claim_webhook_event(self, source: str, key: str, at: datetime) -> bool:
        """Insert the event key unless it exists; ``True`` when it was new."""
        result = await self._session.execute(
            sqlite_insert(WebhookEventRow)
            .values(source=source, event_key=key, seen_at=at)
            .on_conflict_do_nothing()
        )
        return bool(getattr(result, "rowcount", 0))

    async def webhook_event_seen(self, source: str, key: str) -> bool:
        """Return whether the event key is remembered."""
        found = await self._session.execute(
            select(WebhookEventRow.seen_at)
            .where(WebhookEventRow.source == source, WebhookEventRow.event_key == key)
            .limit(1)
        )
        return found.first() is not None

    async def forget_webhook_events(self, before: datetime) -> int:
        """Delete event keys seen before ``before``."""
        result = await self._session.execute(
            delete(WebhookEventRow).where(WebhookEventRow.seen_at < before)
        )
        return int(getattr(result, "rowcount", 0))

    async def add_booking_event(self, event: BookingEvent) -> None:
        """Append an event to a booking's timeline."""
        self._session.add(
            BookingEventRow(
                booking_id=event.booking_id,
                at=event.at,
                kind=event.kind.value,
                detail=event.detail[:128],
                message=event.message[:300],
                version=event.version[:40],
            )
        )
        await self._session.flush()

    async def get_booking_events(self, booking_id: int) -> list[BookingEvent]:
        """Return a booking's timeline, oldest first."""
        rows = await self._session.scalars(
            select(BookingEventRow)
            .where(BookingEventRow.booking_id == booking_id)
            .order_by(BookingEventRow.at, BookingEventRow.id)
        )
        return [
            BookingEvent(r.booking_id, r.at, EventKind(r.kind), r.detail, r.message, r.version)
            for r in rows
        ]

    async def list_bookings(
        self, scope: Scope, group_id: int, lower: datetime, upper: datetime
    ) -> list[BookingOverview]:
        """Return the group's bookings in [lower, upper) with their status, inside ``scope``.

        A refused booking (ADR 0066 step 8) is no appointment and is left out.
        """
        rows = await self._session.execute(
            select(BookingRow, SlotRow, CallStatusRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .join(GroupRow, GroupRow.id == BookingRow.group_id)
            .join(OrganisationRow, OrganisationRow.id == GroupRow.organisation_id)
            .outerjoin(CallStatusRow, CallStatusRow.booking_id == BookingRow.id)
            .where(
                BookingRow.group_id == group_id,
                BookingRow.status.in_([s.value for s in APPOINTMENTS]),
                SlotRow.start >= lower,
                SlotRow.start < upper,
                scope_filter(scope, OrganisationRow.slug, GroupRow.slug),
            )
            .order_by(SlotRow.start, BookingRow.id)
        )
        return [
            BookingOverview(
                _booking(booking, slot),
                call_status_of(status) if status else new_status(booking.id),
            )
            for booking, slot, status in rows
        ]

    async def get_direct_calls(self, group_id: int, since: datetime) -> list[DirectCall]:
        """Return the group's direct calls started at or after ``since``, with their status."""
        rows = await self._session.execute(
            select(
                BookingRow.id,
                BookingRow.status,
                SlotRow.start,
                SlotRow.end,
                CallStatusRow,
                BookingRow.claimed_at,
            )
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .outerjoin(CallStatusRow, CallStatusRow.booking_id == BookingRow.id)
            .where(
                BookingRow.group_id == group_id,
                SlotRow.kind == BookingKind.DIRECT.value,
                SlotRow.start >= since,
            )
            .order_by(SlotRow.start, BookingRow.id)
        )
        return [
            DirectCall(
                booking_id,
                start,
                end,
                status == BookingStatus.CONFIRMED.value,
                call_status_of(call) if call else new_status(booking_id),
                claimed=claimed_at is not None,
            )
            for booking_id, status, start, end, call, claimed_at in rows
        ]

    async def get_call_status(self, booking_id: int) -> CallStatus | None:
        """Return the booking's aggregated call status."""
        row = await self._session.get(CallStatusRow, booking_id)
        return call_status_of(row) if row else None

    async def save_call_status(self, status: CallStatus) -> None:
        """Create or replace the booking's aggregated call status."""
        await self._session.merge(
            CallStatusRow(
                booking_id=status.booking_id,
                call=status.call.value,
                task=status.task.value,
                participants=status.participants,
                host_joined=status.host_joined,
                host_joined_at=status.host_joined_at,
                started_at=status.started_at,
                ended_at=status.ended_at,
                task_created_at=status.task_created_at,
                connected_at=status.connected_at,
                updated_at=status.updated_at,
                fallback=status.fallback,
                lobby_since=status.lobby_since,
                not_picked_up_at=status.not_picked_up_at,
                peak_participants=status.peak_participants,
                guest_joined_at=status.guest_joined_at,
            )
        )
        await self._session.flush()

    async def get_reminder_rules(self, group_id: int) -> list[ReminderRule]:
        """Return the group's reminder rules."""
        rows = await self._session.scalars(
            select(ReminderRuleRow).where(ReminderRuleRow.group_id == group_id)
        )
        return [ReminderRule(ChannelKind(r.channel), r.minutes_before, r.enabled) for r in rows]

    async def update_reminder_rule(
        self, group_id: int, channel: ChannelKind, minutes_before: int, rule: ReminderRule
    ) -> bool:
        """Replace the channel and offset of the group's rule (the unique constraint backs it)."""
        result = await self._session.execute(
            update(ReminderRuleRow)
            .where(
                ReminderRuleRow.group_id == group_id,
                ReminderRuleRow.channel == channel.value,
                ReminderRuleRow.minutes_before == minutes_before,
            )
            .values(channel=rule.channel.value, minutes_before=rule.minutes_before)
        )
        return bool(getattr(result, "rowcount", 0))

    async def add_reminder_rule(self, group_id: int, rule: ReminderRule) -> None:
        """Insert a reminder rule (the unique constraint backs the domain's duplicate check)."""
        self._session.add(
            ReminderRuleRow(
                group_id=group_id,
                channel=rule.channel.value,
                minutes_before=rule.minutes_before,
                enabled=rule.enabled,
            )
        )
        await self._session.flush()

    async def delete_reminder_rule(
        self, group_id: int, channel: ChannelKind, minutes_before: int
    ) -> bool:
        """Delete the group's rule with this channel and offset."""
        result = await self._session.execute(
            delete(ReminderRuleRow).where(
                ReminderRuleRow.group_id == group_id,
                ReminderRuleRow.channel == channel.value,
                ReminderRuleRow.minutes_before == minutes_before,
            )
        )
        return bool(getattr(result, "rowcount", 0))

    async def get_channel_settings(self, organisation_id: int) -> list[ChannelSettings]:
        """Return the organisation's channels; only whether a secret is set, never its value."""
        rows = await self._session.scalars(
            select(ChannelSettingsRow)
            .where(ChannelSettingsRow.organisation_id == organisation_id)
            .order_by(ChannelSettingsRow.channel)
        )
        return [
            ChannelSettings(
                _channel_config(ChannelKind(row.channel), row.settings),
                row.secret_ciphertext is not None,
                row.updated_at,
            )
            for row in rows
        ]

    async def save_channel_settings(
        self, organisation_id: int, config: ChannelConfig, secret: str | None, now: datetime
    ) -> None:
        """Create or replace the channel's settings; seal a new secret, else keep the old one.

        Raises:
            DomainError: ``integration_not_ready`` when a secret is given but no settings key
                is configured (``SETTINGS_ENCRYPTION_KEY``).
        """
        row = await self._session.get(ChannelSettingsRow, (organisation_id, config.channel.value))
        if row is None:
            row = ChannelSettingsRow(organisation_id=organisation_id, channel=config.channel.value)
            self._session.add(row)
        row.settings = json.dumps(asdict(config), sort_keys=True)
        row.updated_at = now
        if secret is not None:
            if self._box is None:
                raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "settings_key")
            row.secret_nonce, row.secret_ciphertext = self._box.seal(
                channel_secret_name(organisation_id, config.channel), secret.encode()
            )
        await self._session.flush()

    async def delete_channel_settings(self, organisation_id: int, channel: ChannelKind) -> bool:
        """Delete the channel's settings and its sealed secret."""
        result = await self._session.execute(
            delete(ChannelSettingsRow).where(
                ChannelSettingsRow.organisation_id == organisation_id,
                ChannelSettingsRow.channel == channel.value,
            )
        )
        return bool(getattr(result, "rowcount", 0))

    async def get_channel_secret(self, organisation_id: int, channel: ChannelKind) -> str | None:
        """Return the channel's decrypted secret, for building its sender in the worker.

        Not part of the ``Transaction`` port: the domain never reads a secret back (ADR 0008).

        Raises:
            DomainError: ``integration_not_ready`` without a settings key.
        """
        row = await self._session.get(ChannelSettingsRow, (organisation_id, channel.value))
        if row is None or row.secret_nonce is None or row.secret_ciphertext is None:
            return None
        if self._box is None:
            raise DomainError(ErrorCode.INTEGRATION_NOT_READY, "settings_key")
        name = channel_secret_name(organisation_id, channel)
        return self._box.open(name, row.secret_nonce, row.secret_ciphertext).decode()

    async def get_group_texts(self, group_id: int) -> dict[tuple[str, str], str]:
        """Return the group's own message texts by ``(locale, block key)``."""
        rows = await self._session.scalars(
            select(GroupTextRow).where(GroupTextRow.group_id == group_id)
        )
        return {(row.locale, row.key): row.text for row in rows}

    async def save_group_text(self, group_id: int, locale: str, key: str, text: str | None) -> None:
        """Store or, with ``None``, delete the group's text of a block in a locale."""
        if text is None:
            await self._session.execute(
                delete(GroupTextRow).where(
                    GroupTextRow.group_id == group_id,
                    GroupTextRow.locale == locale,
                    GroupTextRow.key == key,
                )
            )
            return
        await self._session.merge(
            GroupTextRow(group_id=group_id, locale=locale, key=key, text=text)
        )
        await self._session.flush()

    async def get_organisation_texts(self, organisation_id: int) -> dict[tuple[str, str], str]:
        """Return the organisation's own texts by ``(locale, key)``."""
        rows = await self._session.scalars(
            select(OrganisationTextRow).where(
                OrganisationTextRow.organisation_id == organisation_id
            )
        )
        return {(row.locale, row.key): row.text for row in rows}

    async def save_organisation_text(
        self, organisation_id: int, locale: str, key: str, text: str | None
    ) -> None:
        """Store or, with ``None``, delete the organisation's text of a key in a locale."""
        if text is None:
            await self._session.execute(
                delete(OrganisationTextRow).where(
                    OrganisationTextRow.organisation_id == organisation_id,
                    OrganisationTextRow.locale == locale,
                    OrganisationTextRow.key == key,
                )
            )
            return
        await self._session.merge(
            OrganisationTextRow(organisation_id=organisation_id, locale=locale, key=key, text=text)
        )
        await self._session.flush()

    async def get_all_organisation_texts(self) -> dict[tuple[int, str, str], str]:
        """Return every organisation's texts by ``(organisation id, locale, key)``."""
        rows = await self._session.scalars(select(OrganisationTextRow))
        return {(row.organisation_id, row.locale, row.key): row.text for row in rows}

    async def get_global_texts(self) -> dict[tuple[str, str], str]:
        """Return the platform's own texts by ``(locale, key)``."""
        rows = await self._session.scalars(select(GlobalTextRow))
        return {(row.locale, row.key): row.text for row in rows}

    async def save_global_text(self, locale: str, key: str, text: str | None) -> None:
        """Store or, with ``None``, delete the platform's text of a key in a locale."""
        if text is None:
            await self._session.execute(
                delete(GlobalTextRow).where(
                    GlobalTextRow.locale == locale, GlobalTextRow.key == key
                )
            )
            return
        await self._session.merge(GlobalTextRow(locale=locale, key=key, text=text))
        await self._session.flush()

    async def get_languages(self) -> list[Language]:
        """Return the languages added in the portal."""
        rows = await self._session.scalars(select(LanguageRow))
        return [Language(row.code, row.autonym, row.enabled) for row in rows]

    async def save_language(self, language: Language) -> None:
        """Store or change a language."""
        await self._session.merge(
            LanguageRow(code=language.code, autonym=language.autonym, enabled=language.enabled)
        )
        await self._session.flush()

    async def delete_language(self, code: str) -> int:
        """Delete a language with the platform texts written in it; return how many texts."""
        texts = await self._session.execute(
            delete(GlobalTextRow).where(GlobalTextRow.locale == code)
        )
        await self._session.execute(delete(LanguageRow).where(LanguageRow.code == code))
        return int(getattr(texts, "rowcount", 0) or 0)

    async def get_all_group_terms(self) -> dict[tuple[int, str, str], str]:
        """Return every group's own agent term words by ``(group id, locale, key)``."""
        rows = await self._session.scalars(
            select(GroupTextRow).where(GroupTextRow.key.in_(TERM_KEYS))
        )
        return {(row.group_id, row.locale, row.key): row.text for row in rows}

    async def get_slot_usage(
        self, group_id: int, lower: datetime, upper: datetime
    ) -> list[SlotUsage]:
        """Return capacity and the places taken in existing slots, in one query.

        A place is taken by a booking that holds one and by an open proposal (ADR 0057).
        """
        rows = await self._session.execute(
            select(SlotRow.start, SlotRow.capacity_snapshot, places_taken()).where(
                SlotRow.group_id == group_id,
                SlotRow.start >= lower,
                SlotRow.start < upper,
                SlotRow.kind == BookingKind.SCHEDULED.value,
                legacy_slot(),
            )
        )
        return [SlotUsage(start, capacity, int(count)) for start, capacity, count in rows]

    async def get_slot(self, group_id: int, start: datetime) -> Slot | None:
        """Return the existing slot of the group at ``start``."""
        row = await self._session.scalar(
            select(SlotRow).where(
                SlotRow.group_id == group_id,
                SlotRow.start == start,
                SlotRow.kind == BookingKind.SCHEDULED.value,
                legacy_slot(),
            )
        )
        if row is None:
            return None
        return Slot(row.id, row.group_id, row.start, row.end, row.capacity_snapshot)

    # slot-scope: all
    async def get_slot_by_id(self, slot_id: int) -> Slot | None:
        """Return one slot by id, legacy or pool (the slot of a stored booking, ADR 0122)."""
        row = await self._session.get(SlotRow, slot_id)
        if row is None:
            return None
        return Slot(
            row.id,
            row.group_id,
            row.start,
            row.end,
            row.capacity_snapshot,
            BookingKind(row.kind),
            row.capacity_pool_id,
            row.occupied_until,
        )

    async def add_slot(self, slot: Slot) -> Slot:
        """Insert a slot and return it with its ID."""
        row = SlotRow(
            group_id=slot.group_id,
            start=slot.start,
            end=slot.end,
            capacity_snapshot=slot.capacity_snapshot,
            kind=slot.kind.value,
            capacity_pool_id=slot.capacity_pool_id,
            occupied_until=slot.occupied_until,
        )
        self._session.add(row)
        await self._session.flush()
        return replace(slot, id=row.id)

    async def count_active_bookings(self, slot_id: int) -> int:
        """Return the places taken in the slot: bookings holding one and open proposals."""
        count = await self._session.scalar(
            select(places_taken()).select_from(SlotRow).where(SlotRow.id == slot_id)
        )
        return int(count or 0)

    async def upcoming_starts_for_email(
        self, group_id: int, email: str, after: datetime
    ) -> list[datetime]:
        """Return the starts of the group's scheduled bookings for ``email`` (ADR 0066).

        ``lower()`` on both sides: SQLite folds ASCII only, the same for the stored and the
        submitted address. The address stays in this query; only start times come back.
        """
        starts = await self._session.scalars(
            select(SlotRow.start)
            .select_from(BookingRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .where(
                BookingRow.group_id == group_id,
                BookingRow.status.in_(_HOLDS_PLACE),
                SlotRow.end > after,
                SlotRow.kind == BookingKind.SCHEDULED.value,
                func.lower(BookingRow.email) == func.lower(email),
            )
        )
        return list(starts)

    async def add_booking(self, booking: Booking) -> Booking:
        """Insert a booking and return it with its ID."""
        contact = booking.contact
        row = BookingRow(
            slot_id=booking.slot_id,
            group_id=booking.group_id,
            status=booking.status.value,
            first_name=contact.first_name if contact else None,
            last_name=contact.last_name if contact else None,
            email=contact.email if contact else None,
            phone=contact.phone if contact else None,
            form_answers=answers_json(contact.answers) if contact else None,
            locale=booking.locale,
            consents=",".join(sorted(booking.consents)),
            management_token_hash=booking.token_hash,
            management_token_salt=booking.token_salt,
            public_ref=booking.public_ref or new_public_ref(),
            created_at=booking.created_at,
            cancelled_at=booking.cancelled_at,
            rescheduled_from_id=booking.rescheduled_from_id,
            confirm_by=booking.confirm_by,
            confirmed_at=booking.confirmed_at,
            subject_code=booking.routing.subject if booking.routing else None,
            routing_answers=choice_json(booking.routing),
            flow_id=booking.flow.flow_id if booking.flow else None,
            flow_revision=booking.flow.revision if booking.flow else None,
            calendar_origin_id=booking.calendar_origin_id,
            calendar_sequence=booking.calendar_sequence,
        )
        self._session.add(row)
        await self._session.flush()
        return _booking(row, await self._slot_row(row.slot_id))

    async def find_bookings_by_phone(self, group_id: int, phone: str) -> list[Booking]:
        """Return the group's confirmed bookings with this phone number (ADR 0023 step 2)."""
        result = await self._session.execute(
            select(BookingRow, SlotRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .where(
                BookingRow.group_id == group_id,
                BookingRow.phone == phone,
                BookingRow.status == BookingStatus.CONFIRMED.value,
            )
            .order_by(BookingRow.id)
        )
        return [_booking(*found) for found in result.all()]

    async def get_booking(self, booking_id: int, *, group_id: int | None = None) -> Booking | None:
        """Return the booking with ``booking_id``; with ``group_id`` only if it is that group's."""
        query = (
            select(BookingRow, SlotRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .where(BookingRow.id == booking_id)
        )
        if group_id is not None:
            query = query.where(BookingRow.group_id == group_id)
        result = await self._session.execute(query)
        found = result.one_or_none()
        return _booking(*found) if found else None

    async def purge_personal_data(self, booking_id: int, now: datetime) -> None:
        """Delete the personal fields and provider links of a booking (ADR 0102 point 11).

        Sets every column of ``privacy.PURGED_FIELDS`` to NULL, empties the message of the
        booking's timeline events, deletes the booking's chat messages (``privacy.CHAT_FIELDS``),
        replaces the management token hash by a random value (the
        column is unique and not null; the old hash can no longer find the booking) and records
        ``pii_purged_at``. The salt stays: without the token it identifies nothing.

        Storage only: what follows a purge is decided by ``app.domain.retention.purge_booking``.
        """
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(
                {
                    **dict.fromkeys(PURGED_FIELDS),
                    "management_token_hash": secrets.token_hex(32),
                    "pii_purged_at": now,
                }
            )
        )
        await self._session.execute(
            update(BookingEventRow)
            .where(BookingEventRow.booking_id == booking_id)
            .values(message="")
        )
        # ADR 0121 step 5: the pseudonym on the work items of the booking's request goes with it
        # (``privacy.REQUEST_DERIVED_FIELDS``); the request's states and times stay.
        await self._session.execute(
            update(WorkItemRow)
            .where(
                WorkItemRow.request_id.in_(
                    select(ServiceRequestRow.id).where(ServiceRequestRow.booking_id == booking_id)
                )
            )
            .values({name: None for name in REQUEST_DERIVED_FIELDS})
        )
        # ADR 0123 step 7b: the text of the booking's chat is personal data (``CHAT_FIELDS``).
        await self.delete_call_messages(booking_id)
        # ADR 0093 point 5: a purged booking leaves every participant link session.
        await self._session.execute(
            delete(ParticipantLinkBookingRow).where(
                ParticipantLinkBookingRow.booking_id == booking_id
            )
        )

    async def get_booking_by_public_ref(self, public_ref: str) -> Booking | None:
        """Return the booking named by ``public_ref`` (ADR 0093)."""
        result = await self._session.execute(
            select(BookingRow, SlotRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .where(BookingRow.public_ref == public_ref)
        )
        found = result.one_or_none()
        return _booking(*found) if found else None

    async def get_booking_by_token_hash(self, token_hash: str) -> Booking | None:
        """Return the booking whose management token hashes to ``token_hash``."""
        result = await self._session.execute(
            select(BookingRow, SlotRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .where(BookingRow.management_token_hash == token_hash)
        )
        found = result.one_or_none()
        return _booking(*found) if found else None

    async def save_booking(self, booking: Booking) -> None:
        """Persist the mutable fields of a booking (status, times, closure, reason)."""
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking.id)
            .values(
                status=booking.status.value,
                cancelled_at=booking.cancelled_at,
                closure_id=booking.closure_id,
                change_reason=booking.change_reason.value if booking.change_reason else None,
                rebook_by=booking.rebook_by,
                rebook_requested_at=booking.rebook_requested_at,
                confirmed_at=booking.confirmed_at,
            )
        )

    async def save_contact(self, booking_id: int, contact: Contact) -> None:
        """Replace the booking's contact columns and answers (ADR 0056 point 10)."""
        await self._session.execute(
            update(BookingRow)
            .where(BookingRow.id == booking_id)
            .values(
                first_name=contact.first_name,
                last_name=contact.last_name,
                email=contact.email,
                phone=contact.phone,
                form_answers=answers_json(contact.answers),
            )
        )

    async def replace_jobs(self, booking_id: int, jobs: Sequence[PlannedJob]) -> None:
        """Delete the booking's pending jobs and insert ``jobs``.

        A job that outlives a purge (``OUTLIVES_PURGE``) is never deleted here.
        """
        await self._session.execute(
            delete(JobRow).where(
                JobRow.booking_id == booking_id,
                JobRow.status == _PENDING,
                JobRow.type.not_in(stored_job_values(OUTLIVES_PURGE)),
            )
        )
        await self.add_jobs(booking_id, jobs)

    async def add_jobs(self, booking_id: int, jobs: Sequence[PlannedJob]) -> None:
        """Insert ``jobs`` for the booking next to its pending jobs."""
        if jobs:
            await self._session.execute(
                insert(JobRow),
                [
                    {
                        "booking_id": booking_id,
                        "type": job.type.value,
                        "run_at": job.run_at,
                        "pinned_start": job.pinned_start,
                        "channel": job.channel.value if job.channel else None,
                    }
                    for job in jobs
                ],
            )

    async def delete_pending_jobs(self, booking_id: int, types: Collection[JobType]) -> None:
        """Delete the booking's pending jobs of the given types."""
        await self._session.execute(
            delete(JobRow).where(
                JobRow.booking_id == booking_id,
                JobRow.status == _PENDING,
                JobRow.type.in_(stored_job_values(types)),
            )
        )

    async def claim_booking_job(self, booking_id: int, job_type: JobType, now: datetime) -> bool:
        """Mark the booking's pending job of ``job_type`` running, like ``claim_due`` does."""
        result = await self._session.execute(
            update(JobRow)
            .where(
                JobRow.booking_id == booking_id,
                JobRow.type.in_(stored_job_values([job_type])),
                JobRow.status == _PENDING,
            )
            .values(status=_RUNNING, claimed_at=now, attempts=JobRow.attempts + 1)
        )
        return bool(result.rowcount)  # type: ignore[attr-defined]

    async def finish_booking_job(self, booking_id: int, job_type: JobType, *, done: bool) -> None:
        """Mark a job claimed with ``claim_booking_job`` done, or pending again."""
        await self._session.execute(
            update(JobRow)
            .where(
                JobRow.booking_id == booking_id,
                JobRow.type.in_(stored_job_values([job_type])),
                JobRow.status == _RUNNING,
            )
            .values(status=_DONE if done else _PENDING, last_error=None)
        )

    async def active_jobs(self, limit: int) -> ActiveJobs:
        """Return the first ``limit`` running or failed jobs and their count, no payload.

        Running jobs first (newest claim first), then failed ones (latest due first).
        """
        states = [_RUNNING, JobState.FAILED.value]
        since = func.coalesce(JobRow.claimed_at, JobRow.run_at)
        rows = await self._session.execute(
            select(JobRow.type, JobRow.status, JobRow.claimed_at, JobRow.run_at, JobRow.attempts)
            .where(JobRow.status.in_(states))
            .order_by(case((JobRow.status == _RUNNING, 0), else_=1), since.desc())
            .limit(limit)
        )
        total = await self._session.scalar(
            select(func.count()).select_from(JobRow).where(JobRow.status.in_(states))
        )
        return ActiveJobs(
            [
                ActiveJob(JobType(job_type), JobState(status), claimed_at or run_at, attempts)
                for job_type, status, claimed_at, run_at, attempts in rows
            ],
            int(total or 0),
        )

    async def get_booking_jobs(self, booking_id: int) -> list[JobSummary]:
        """Return the booking's jobs, oldest first (ADR 0068)."""
        rows = await self._session.scalars(
            select(JobRow).where(JobRow.booking_id == booking_id).order_by(JobRow.run_at, JobRow.id)
        )
        return [
            JobSummary(
                JobType(r.type),
                JobStatus(r.status),
                r.run_at,
                int(r.attempts or 0),
                r.last_error or "",
                ChannelKind(r.channel) if r.channel else None,
            )
            for r in rows
        ]

    async def count_group_jobs(self, group_id: int, overdue_before: datetime) -> JobCounts:
        """Count the group's failed jobs and its pending jobs planned before ``overdue_before``."""
        failed = await self._session.scalar(
            select(func.count(JobRow.id))
            .join(BookingRow, BookingRow.id == JobRow.booking_id)
            .where(BookingRow.group_id == group_id, JobRow.status == JobStatus.FAILED.value)
        )
        overdue = await self._session.scalar(
            select(func.count(JobRow.id))
            .join(BookingRow, BookingRow.id == JobRow.booking_id)
            .where(
                BookingRow.group_id == group_id,
                JobRow.status == _PENDING,
                JobRow.run_at < overdue_before,
            )
        )
        return JobCounts(int(failed or 0), int(overdue or 0))

    async def count_jobs(self, overdue_before: datetime) -> QueueCounts:
        """Count the jobs of the whole installation by status, in one read (ADR 0159)."""
        overdue = and_(JobRow.status == _PENDING, JobRow.run_at < overdue_before)
        states = (JobRow.status == _PENDING, overdue, JobRow.status == _RUNNING)
        row = (
            await self._session.execute(
                select(
                    *(func.count(case((state, 1))) for state in states),
                    func.count(case((JobRow.status == JobStatus.FAILED.value, 1))),
                )
            )
        ).one()
        return QueueCounts(*(int(count) for count in row))

    async def get_shortfall_acceptances(
        self, group_id: int, lower: datetime, upper: datetime
    ) -> list[ShortfallAcceptance]:
        """Return the group's accepted shortfalls of slots starting in [lower, upper)."""
        rows = await self._session.scalars(
            select(ShortfallAcceptanceRow)
            .where(
                ShortfallAcceptanceRow.group_id == group_id,
                ShortfallAcceptanceRow.start >= lower,
                ShortfallAcceptanceRow.start < upper,
            )
            .order_by(ShortfallAcceptanceRow.start)
        )
        return [acceptance_from_row(r) for r in rows]

    async def save_shortfall_acceptance(self, acceptance: ShortfallAcceptance) -> None:
        """Store a planner's acceptance; it replaces an earlier one for the same slot."""
        await self._session.merge(
            ShortfallAcceptanceRow(
                group_id=acceptance.group_id,
                start=acceptance.start,
                agents=acceptance.agents,
                booked=acceptance.booked,
                accepted_at=acceptance.accepted_at,
                actor=acceptance.actor,
            )
        )

    async def get_shortfall_watches(self, group_id: int) -> list[ShortfallWatch]:
        """Return the group's shortfall watches (ADR 0057 point 6), earliest slot first."""
        rows = await self._session.scalars(
            select(ShortfallWatchRow)
            .where(ShortfallWatchRow.group_id == group_id)
            .order_by(ShortfallWatchRow.slot_start)
        )
        return [
            ShortfallWatch(r.group_id, r.slot_start, r.fingerprint, r.first_seen_at, r.notified_at)
            for r in rows
        ]

    async def save_shortfall_watches(self, watches: Sequence[ShortfallWatch]) -> None:
        """Store the watches; one for a slot already watched replaces it."""
        for w in watches:
            await self._session.merge(
                ShortfallWatchRow(
                    group_id=w.group_id,
                    slot_start=w.slot_start,
                    fingerprint=w.fingerprint,
                    first_seen_at=w.first_seen_at,
                    notified_at=w.notified_at,
                )
            )

    async def delete_shortfall_watches(self, group_id: int, starts: Sequence[datetime]) -> None:
        """Forget the group's watches of the slots starting at ``starts``."""
        if starts:
            await self._session.execute(
                delete(ShortfallWatchRow).where(
                    ShortfallWatchRow.group_id == group_id,
                    ShortfallWatchRow.slot_start.in_(list(starts)),
                )
            )

    async def count_audit_events(
        self,
        action: str,
        since: datetime,
        *,
        actor: str | None = None,
        outcome: Outcome | None = None,
    ) -> int:
        """Return how many events with ``action`` happened since then, narrowed by actor/outcome."""
        query = (
            select(func.count())
            .select_from(AuditEventRow)
            .where(AuditEventRow.action == action, AuditEventRow.at >= since)
        )
        if actor is not None:
            query = query.where(AuditEventRow.actor == actor)
        if outcome is not None:
            query = query.where(AuditEventRow.outcome == outcome.value)
        return int(await self._session.scalar(query) or 0)

    async def get_closures(self, group_id: int, now: datetime) -> list[Closure]:
        """Return the group's closures that have not ended at ``now``, earliest first."""
        rows = await self._session.scalars(
            select(ClosureRow)
            .where(
                ClosureRow.group_id == group_id,
                or_(ClosureRow.ends_at.is_(None), ClosureRow.ends_at > now),
            )
            .order_by(ClosureRow.starts_at, ClosureRow.id)
        )
        return [await self._with_notices(row) for row in rows]

    async def get_closure(self, closure_id: int) -> Closure | None:
        """Return the closure with ``closure_id``."""
        row = await self._session.get(ClosureRow, closure_id)
        return await self._with_notices(row) if row else None

    async def add_closure(self, closure: Closure) -> Closure:
        """Insert a closure with its notices and return it with its id."""
        row = ClosureRow(
            group_id=closure.group_id,
            starts_at=closure.starts_at,
            ends_at=closure.ends_at,
            created_at=closure.created_at,
            contacts=_contacts_column(closure.contacts),
        )
        self._session.add(row)
        await self._session.flush()
        await self._save_notices(row.id, closure)
        return await self._with_notices(row)

    async def save_closure(self, closure: Closure) -> None:
        """Store the window, the notices, headings and contacts of an existing closure."""
        await self._session.execute(
            update(ClosureRow)
            .where(ClosureRow.id == closure.id)
            .values(
                starts_at=closure.starts_at,
                ends_at=closure.ends_at,
                contacts=_contacts_column(closure.contacts),
            )
        )
        if closure.id is not None:
            await self._save_notices(closure.id, closure)

    async def find_confirmed_bookings(
        self, group_id: int, lower: datetime, upper: datetime | None, *, include_pool: bool = False
    ) -> list[Booking]:
        """Return the group's confirmed scheduled bookings with lower <= start < upper.

        Bookings on pool slots only with ``include_pool`` (an emergency closure suspends them).
        """
        return await self._scheduled(
            group_id, lower, upper, {BookingStatus.CONFIRMED}, include_pool=include_pool
        )

    async def find_agenda_bookings(
        self, group_id: int, lower: datetime, upper: datetime
    ) -> list[Booking]:
        """Return the group's scheduled bookings in the agenda (``IN_AGENDA``) in [lower, upper)."""
        return await self._scheduled(group_id, lower, upper, IN_AGENDA)

    async def _scheduled(
        self,
        group_id: int,
        lower: datetime,
        upper: datetime | None,
        statuses: Collection[BookingStatus],
        *,
        include_pool: bool = False,
    ) -> list[Booking]:
        """Return the group's scheduled bookings with one of ``statuses``, by start.

        Legacy slots only, unless ``include_pool``.
        """
        query = (
            select(BookingRow, SlotRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .where(
                BookingRow.group_id == group_id,
                BookingRow.status.in_([status.value for status in statuses]),
                SlotRow.kind == BookingKind.SCHEDULED.value,
                SlotRow.start >= lower,
            )
        )
        if not include_pool:
            query = query.where(legacy_slot())
        if upper is not None:
            query = query.where(SlotRow.start < upper)
        rows = await self._session.execute(query.order_by(SlotRow.start, BookingRow.id))
        return [_booking(booking, slot) for booking, slot in rows]

    async def list_suspended_bookings(
        self, scope: Scope, group_id: int, status: BookingStatus = BookingStatus.SUSPENDED
    ) -> list[Booking]:
        """Return the group's bookings on hold with ``status``, earliest first, in ``scope``."""
        rows = await self._session.execute(
            select(BookingRow, SlotRow)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .join(GroupRow, GroupRow.id == BookingRow.group_id)
            .join(OrganisationRow, OrganisationRow.id == GroupRow.organisation_id)
            .where(
                BookingRow.group_id == group_id,
                BookingRow.status == status.value,
                scope_filter(scope, OrganisationRow.slug, GroupRow.slug),
            )
            .order_by(SlotRow.start, BookingRow.id)
        )
        return [_booking(booking, slot) for booking, slot in rows]

    async def list_new_bookings(
        self, scope: Scope, group_id: int, since: datetime, now: datetime
    ) -> list[NewBooking]:
        """Return the group's coming bookings made in [since, now), newest first, in ``scope``."""
        first = aliased(BookingRow)
        made = func.coalesce(first.created_at, BookingRow.created_at)
        rows = await self._session.execute(
            select(BookingRow, SlotRow, first.created_at)
            .join(SlotRow, SlotRow.id == BookingRow.slot_id)
            .join(GroupRow, GroupRow.id == BookingRow.group_id)
            .join(OrganisationRow, OrganisationRow.id == GroupRow.organisation_id)
            .outerjoin(first, first.id == BookingRow.calendar_origin_id)
            .where(
                BookingRow.group_id == group_id,
                BookingRow.status.in_([status.value for status in IN_AGENDA]),
                SlotRow.kind == BookingKind.SCHEDULED.value,
                SlotRow.start > now,
                made >= since,
                made < now,
                scope_filter(scope, OrganisationRow.slug, GroupRow.slug),
            )
            .order_by(made.desc(), BookingRow.id.desc())
        )
        return [
            NewBooking(_booking(booking, slot), made_first or booking.created_at)
            for booking, slot, made_first in rows
        ]

    async def latest_suspended_end(self, closure_id: int) -> datetime | None:
        """Return the latest slot end of the bookings still on hold in the closure."""
        found = await self._session.scalar(
            select(func.max(SlotRow.end))
            .join(BookingRow, BookingRow.slot_id == SlotRow.id)
            .where(
                BookingRow.closure_id == closure_id,
                BookingRow.status == BookingStatus.SUSPENDED.value,
                BookingRow.pii_purged_at.is_(None),
            )
        )
        return found

    async def _with_notices(self, row: ClosureRow) -> Closure:
        """Return the closure of ``row`` with its notices."""
        notices = await self._session.scalars(
            select(ClosureNoticeRow).where(ClosureNoticeRow.closure_id == row.id)
        )
        return closure_from_row(row, list(notices), await page_image(self._session, row.image_id))

    async def _save_notices(self, closure_id: int, closure: Closure) -> None:
        """Replace the notices and headings of ``closure_id`` with those of ``closure``."""
        await self._session.execute(
            delete(ClosureNoticeRow).where(ClosureNoticeRow.closure_id == closure_id)
        )
        self._session.add_all(
            ClosureNoticeRow(
                closure_id=closure_id,
                locale=locale,
                text=text,
                heading=closure.headings.get(locale),
            )
            for locale, text in closure.notices.items()
        )
        await self._session.flush()

    async def _slot_row(self, slot_id: int) -> SlotRow:
        """Return the slot row of a booking (it always exists: foreign key)."""
        row = await self._session.get(SlotRow, slot_id)
        if row is None:  # pragma: no cover - guarded by the foreign key
            raise LookupError("slot missing")
        return row


class SqlUnitOfWork:
    """``UnitOfWork`` over an ``AsyncEngine``.

    After a transaction commits, the audit events it wrote go to ``sink`` once (ADR 0034);
    after a rollback they go nowhere, as the rows they describe.

    Args:
        engine: Engine created by ``app.adapters.db.engine.create_engine``.
        box: Seals channel secrets (ADR 0008); without it they cannot be stored or read.
        sink: Receives committed audit events; ``None`` ships nothing (tests, the CLI).
        usage_enabled: Whether usage facts are written (``reporting_enabled``, read live);
            on by default, so the CLI and tests write them like the web process does.
        usage_to_log: Whether a committed usage fact is also written as the log line ``usage.fact``
            (``reporting_usage_events_to_log``, read live); off by default.
    """

    def __init__(
        self,
        engine: AsyncEngine,
        box: SecretBox | None = None,
        sink: EventSink | None = None,
        usage_enabled: Callable[[], bool] = lambda: True,
        usage_to_log: Callable[[], bool] = lambda: False,
    ) -> None:
        """Store the engine, the secret box, the sink and the usage switches."""
        self._engine = engine
        self._box = box
        self._sink = sink
        self._usage_enabled = usage_enabled
        self._usage_to_log = usage_to_log

    @asynccontextmanager
    async def read(self) -> AsyncIterator[SqlTransaction]:
        """Open a read transaction: a deferred ``BEGIN``; on PostgreSQL ``REPEATABLE READ``."""
        async with AsyncSession(self._engine, expire_on_commit=False) as session:
            async with session.begin():
                if is_postgresql(self._engine):
                    await session.connection(
                        execution_options={
                            "isolation_level": "REPEATABLE READ",
                            "postgresql_readonly": True,
                        }
                    )
                    await apply_limits(session)
                tx = SqlTransaction(session, self._box, self._usage_enabled)
                yield tx
        self._emit(tx)

    @asynccontextmanager
    async def locked(self) -> AsyncIterator[SqlTransaction]:
        """Open a write transaction holding the database-wide write lock; commit on success.

        The lock is ``BEGIN IMMEDIATE`` on SQLite and one advisory lock on PostgreSQL.

        Raises:
            DomainError: ``database_busy`` if the write lock is not obtained in time.
        """
        async with locked_session(self._engine) as session:
            tx = SqlTransaction(session, self._box, self._usage_enabled)
            yield tx
        self._emit(tx)

    def _emit(self, tx: SqlTransaction) -> None:
        """Hand the audit events to the sink and the usage facts to the log, after the commit."""
        if self._sink is not None and tx.written_events:
            self._sink.emit(tx.written_events)
        if tx.written_usage and self._usage_to_log():
            try:
                for fact in tx.written_usage:
                    log.info("usage.fact", **fact_fields(fact))
            except Exception as exc:  # after commit nothing may fail the request
                log.error("usage.emit_failed", error=type(exc).__name__)


@asynccontextmanager
async def locked_session(engine: AsyncEngine) -> AsyncIterator[AsyncSession]:
    """Yield a session whose transaction holds the write lock; commit on success.

    ``BEGIN IMMEDIATE`` on SQLite, the advisory lock on PostgreSQL. Shared by the unit of work and
    the job queue, so every writer takes the lock the same way and every write is measured the same
    way (ADR 0036 point 4): how long it waited for the lock, how long it held the transaction, and
    whether it gave up (a busy timeout).

    Raises:
        DomainError: ``database_busy`` if the write lock is not obtained in time.
    """
    started: float | None = None
    waited = 0.0
    busy = False
    began = False
    finished: float | None = None
    try:
        async with engine.connect() as raw:
            started = perf_counter()  # the pool's delay is not the lock's
            if is_postgresql(engine):
                connection = raw
            else:
                connection = await raw.execution_options(**{BEGIN_MODE_OPTION: "IMMEDIATE"})
                connection.sync_connection.info[LOCK_WAIT_INFO] = 0.0  # type: ignore[union-attr]
            info = connection.sync_connection.info  # type: ignore[union-attr]
            async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                try:
                    async with session.begin():
                        began = True
                        if is_postgresql(engine):
                            waited = await take_write_lock(session)
                        yield session
                except DBAPIError as exc:
                    if is_lock_timeout(exc):
                        busy = True
                        raise DomainError(ErrorCode.DATABASE_BUSY) from exc
                    raise
                finally:
                    finished = perf_counter()  # the lock is released; closing is not its time
                    if not is_postgresql(engine):
                        waited = float(info.get(LOCK_WAIT_INFO, 0.0))
    finally:
        if started is not None and (began or busy):  # a failed start never held the lock
            total = (finished if finished is not None else perf_counter()) - started
            RECORDER.record(
                wait_seconds=total if busy else waited,
                held_seconds=max(total - waited, 0.0),
                busy=busy,
            )
