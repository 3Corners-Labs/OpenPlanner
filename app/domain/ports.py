"""Ports: Protocols for everything outside the domain.

Adapters in ``app.adapters`` implement them; tests use the fakes in ``tests/fakes``.
External systems still to come with their work package: ``VideoProvider`` (WP5, including
live meeting status per ADR 0010), ``ContactCenterDispatcher`` (WP6, ADR 0007; one per
``ContactCenterKind``, ADR 0032),
``IdentityProvider`` (WP7).
"""

from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Protocol

from app.domain.admin_sessions import AdminSession, EndReason
from app.domain.agenda import ShortfallAcceptance
from app.domain.agenda_records import AgendaRange, AgendaRecords
from app.domain.alert_model import AlertTarget, DeliveryState, RenderedAlert
from app.domain.api_clients import AccessToken, ApiClient, ApiSettings
from app.domain.audit import AuditEntry, AuditEvent, AuditFilter, Category, Outcome
from app.domain.authorization import CustomRole, Scope
from app.domain.auto_rebooking import ShortfallWatch
from app.domain.booking import (
    Booking,
    BookingStatus,
    Claim,
    Contact,
    MeetingRef,
    Slot,
    SlotUsage,
    TrialCall,
)
from app.domain.booking_rollup import DayCount, RollableBooking
from app.domain.branding import Branding, FontFile, FontRole, Logo
from app.domain.call_chat import CallMessage, ChatState
from app.domain.calls import (
    BookingEvent,
    BookingOverview,
    CallStatus,
    ContactCenterTask,
    EventKind,
    MeetingRequest,
    MeetingStatus,
    ParticipantMessage,
    TaskSnapshot,
)
from app.domain.capacity import CapacityPool, PoolFlows
from app.domain.change_requests import ChangeRequest
from app.domain.channel_settings import ChannelConfig, ChannelSettings
from app.domain.channels import ChannelKind, ReminderRule
from app.domain.checks import Finding, GroupCheck
from app.domain.closure import Closure
from app.domain.configuration_changes import Change, ConfigurationSnapshot
from app.domain.configuration_values import Secret
from app.domain.connection_health import (
    HealthEntry,
    InboundEvent,
    Platform,
    RequestSample,
    StaleTask,
)
from app.domain.contact_center import (
    ConnectionChange,
    ContactCenterKind,
    ContactCenterRouting,
    ContactCenterTaskRef,
    OrganisationConnection,
    Registration,
    TaskKind,
)
from app.domain.contact_center_provisioning import (
    GroupNeeds,
    Inventory,
    ObjectKind,
    ProvisionedObject,
    ProvisioningValues,
    Wanted,
)
from app.domain.contacts import ContactBlock
from app.domain.data_migrations import DataMigrationProgress
from app.domain.db_load import LoadCell
from app.domain.diagnostic_mode import DiagnosticMode
from app.domain.direct_queue import DirectCall
from app.domain.embedding import AllowedOrigins
from app.domain.entitlements import Directory, LoginClaims
from app.domain.form_fields import FormDefinition
from app.domain.guest_access import GuestAccess
from app.domain.held_changes import HeldChange
from app.domain.holidays import GroupHolidays, Holiday, HolidayCalendar
from app.domain.identity_providers import GeneratedKey, OrganisationProvider, SigningKey
from app.domain.images import ImageFile, ImageText
from app.domain.instruction import InstructionFile, InstructionKind, InstructionRef
from app.domain.job_plan import JobCounts, JobSummary, JobType, PlannedJob, QueueCounts
from app.domain.languages import Language
from app.domain.log_destinations import DestinationStatus, LogDestination
from app.domain.login_domains import DomainClaim, RetiredSuffix
from app.domain.mail_domain import MailDomainCheck
from app.domain.maintenance import MaintenanceState
from app.domain.new_bookings import NewBooking
from app.domain.own_certificate import HostKeys, OwnCertificate, ParsedChain, ParsedKey
from app.domain.participant_links import LinkSession
from app.domain.pool_accounting import Commitment
from app.domain.pool_staffing import PoolStaffing
from app.domain.public_address import AddressCheck, AddressKind, InstanceReply
from app.domain.report_digest import RunStatus, Subscription
from app.domain.reschedule_proposal import HeldProposal
from app.domain.retention import DueBooking, RetentionFacts
from app.domain.routing import GroupRouting
from app.domain.scenarios import ClosureScenario
from app.domain.scheduling import (
    Group,
    GroupSummary,
    Organisation,
    ScheduleOverride,
    ScheduleRule,
)
from app.domain.secret_references import StoreConnection
from app.domain.service_flows import FlowRevision, FlowState, ServiceFlow
from app.domain.service_requests import (
    HandlingState,
    RequestPersonalData,
    ServiceRequest,
    UnclaimedBooking,
    WorkItem,
    WorkItemState,
)
from app.domain.skills import Skill, SkillUsage
from app.domain.slot_close import EndedSlots
from app.domain.staff import (
    GrantHolders,
    RefusedEntitlement,
    StaffFilter,
    StaffMember,
    StaffStatus,
)
from app.domain.staff_directory import DirectoryUser, NewStaffMember, StaffAction
from app.domain.tasks import ActiveJobs
from app.domain.tls import CertificateCheck, ProbeResult
from app.domain.updates import (
    ListedRelease,
    ReleaseCheck,
    RunningVersion,
    SupportLine,
    UpdateRequest,
)
from app.domain.usage import StaffFact, UsageCell, UsageFact
from app.domain.usage_backfill import BackfillBooking
from app.domain.usage_report import DayStatusCount, ReportGroup
from app.domain.usage_report_pools import PoolInputs
from app.domain.usage_rollup import UsageBatch, UsagePruned, UsageState
from app.domain.usage_staff import StaffCell
from app.domain.wallboard_link import WallboardLink
from app.domain.webex_connection import (
    MovePlan,
    WebexConnection,
    WebexConnectionChange,
)
from app.domain.webhook_secrets import Sighting, WebhookSecrets
from app.domain.worker_check import WorkerHeartbeat


class EventSink(Protocol):
    """Ships committed audit events to the log platform (ADR 0034).

    Called once per committed transaction with the events it wrote, never after a rollback.
    """

    def emit(self, events: Sequence[AuditEvent]) -> None:
        """Hand the events on; must not raise, a failure is only logged."""
        ...


class LogDestinationSender(Protocol):
    """Delivers batches of log lines to one log destination (ADR 0085).

    One adapter per ``DestinationKind``, built from a destination and its opened credential.
    """

    async def send(self, lines: Sequence[str]) -> None:
        """Deliver the lines in order, each one JSON object, already masked.

        Raises:
            DeliveryError: With a machine reason; the caller keeps the batch and retries.
        """
        ...

    async def aclose(self) -> None:
        """Release the connection."""
        ...


class Clock(Protocol):
    """Source of the current time. Injected so that time-based rules are testable."""

    def now(self) -> datetime:
        """Return the current instant as a timezone-aware UTC datetime."""
        ...


@dataclass(frozen=True)
class Attachment:
    """A file attached to a message, e.g. the ``.ics`` calendar entry."""

    filename: str
    content_type: str
    data: bytes = field(repr=False)


@dataclass(frozen=True)
class OutboundMessage:
    """A message to one participant. Contains personal data: keep it in memory only."""

    channel: ChannelKind
    recipient: str = field(repr=False)
    subject: str = field(repr=False)
    text: str = field(repr=False)
    html: str | None = field(default=None, repr=False)
    attachments: tuple[Attachment, ...] = ()


class MessageSender(Protocol):
    """Delivers messages on one channel (ADR 0009): SMTP for email, an SMS gateway for SMS."""

    async def send(self, message: OutboundMessage) -> None:
        """Deliver ``message``; raise on failure so the job is retried."""
        ...


class AlertSender(Protocol):
    """Delivers an alert to one address of its channel (ADR 0082 point 9).

    Email through the organisation's mail channel, a Webex space through the organisation's
    bot. Raises ``IntegrationError`` on failure, so the delivery is retried.
    """

    async def send(self, address: str, alert: RenderedAlert) -> None:
        """Deliver ``alert`` to ``address`` (an email address or a Webex room id)."""
        ...


class AlertSenders(Protocol):
    """Finds the sender of an alert target, or ``None`` when its channel is not set up."""

    async def sender(self, target: AlertTarget) -> AlertSender | None:
        """Return the sender of ``target``'s channel in its scope."""
        ...


class BotTokenStore(Protocol):
    """The Webex bot tokens of the platform and the organisations, sealed (ADR 0082 point 9)."""

    async def has_token(self, organisation_id: int | None) -> bool:
        """Return whether the scope (``None``: the platform) has a bot token."""
        ...

    async def save(self, organisation_id: int | None, token: str | None, now: datetime) -> None:
        """Store the scope's bot token; ``None`` removes it."""
        ...


class SenderDirectory(Protocol):
    """Finds the sender of an organisation's channel (ADR 0022).

    The organisation's own settings come first, else the installation's fallback for email.
    """

    async def sender(self, organisation_id: int, channel: ChannelKind) -> MessageSender | None:
        """Return the sender, or ``None`` when the organisation has none on ``channel``."""
        ...


@dataclass(frozen=True)
class LoginStart:
    """Where to send an admin to log in, and the secrets to check the answer with.

    ``state``, ``nonce`` and ``code_verifier`` are kept in the signed session until the
    identity provider redirects back; they are never logged.
    """

    url: str
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    code_verifier: str = field(repr=False)


class IdentityError(Exception):
    """Login failed; ``code`` says why (``token_exchange_failed``, ``invalid_token``, …).

    ``subject`` is the qualified subject when the ID token was verified and the login was still
    refused, so the audit log can name the person; empty otherwise.
    """

    def __init__(self, code: str, subject: str = "") -> None:
        """Store the code, which is also the message, and the subject."""
        super().__init__(code)
        self.code = code
        self.subject = subject


@dataclass(frozen=True)
class OrganisationLogin:
    """A login through an organisation provider, before the domain check (ADR 0083 point 15).

    Attributes:
        claims: The claims as ``finish_login`` returns them (subject qualified, MFA applied).
        email: The ``email`` claim; personal data, used for the domain check and never logged.
            (The verified address of the login is also in ``claims.email``, ADR 0117 step 10b.)
        email_verified: The ``email_verified`` claim, ``None`` when absent.
    """

    claims: LoginClaims
    email: str | None = field(repr=False)
    email_verified: bool | None


@dataclass(frozen=True)
class LoginTestReport:
    """What a guided test login through an organisation provider showed (ADR 0083 point 9).

    Only names and verdicts: the claim names that arrived, whether ``email_verified`` was
    true, the domain of the ``email`` claim (never the address), and the claims as the login
    would read them. The superuser sees it; no session is started from it.

    Attributes:
        claims: The claims as ``finish_login`` would return them.
        claim_names: The names of the claims in the ID token, sorted and bounded.
        email_verified: The ``email_verified`` claim, ``None`` when absent.
        email_domain: The part after ``@`` of the ``email`` claim, ``None`` when absent.
        mfa_shown: Whether the token showed a second factor under the provider's accepted
            ``amr``/``acr`` values (ADR 0100).
    """

    claims: LoginClaims
    claim_names: tuple[str, ...]
    email_verified: bool | None
    email_domain: str | None
    mfa_shown: bool = False


class DiscoveryFetcher(Protocol):
    """Fetches a provider's discovery document through the outbound guard (ADR 0083 point 8)."""

    async def fetch(self, url: str) -> Mapping[str, object]:
        """Return the JSON document at ``url``.

        Raises:
            IdentityError: ``discovery_failed`` when it cannot be fetched or is no JSON object,
                or the guard's reason (``not_https``, ``not_public``, ``redirect``, …).
        """
        ...


class SigningKeys(Protocol):
    """Generates the key pair a provider signs its client assertions with (point 6)."""

    def generate(self) -> GeneratedKey:
        """Return a fresh EC P-256 key pair with a unique key id."""
        ...


REASON_LIMIT = 300
"""Longest provider reason kept on an error or an event (the column size, ADR 0065)."""


class IntegrationError(Exception):
    """A call to a platform failed; ``code`` says why, ``retryable`` whether to try again.

    The code is a short machine key (``unauthorized``, ``rate_limited``, ``server_error``,
    ``rejected``); it never contains response bodies, which could hold personal data.
    ``reason`` is the provider's own explanation (ADR 0065): set only by adapters for requests
    that carry no participant data, with addresses masked and cut at ``REASON_LIMIT``; it is kept
    with the failure on the timeline and the system event, so admins read it on the page.
    """

    def __init__(
        self, code: str, *, retryable: bool, reason: str = "", ambiguous: bool = False
    ) -> None:
        """Store the code, whether a retry can help, and the provider's reason, if any.

        ``ambiguous`` says the request may have reached the platform before it failed (a read
        timeout, a broken connection, a gateway timeout): whether it took effect is unknown. A
        create with such an outcome is reconciled, never retried (ADR 0121 step 6b).
        """
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.reason = reason[:REASON_LIMIT]
        self.ambiguous = ambiguous


@dataclass(frozen=True)
class RequestRecord:
    """One HTTP request an adapter made to a platform (ADR 0068): codes and numbers only.

    Attributes:
        method: ``POST``, ``DELETE``, ...
        path: The URL path without its query string (a query may carry an address).
        status: The HTTP status, or ``0`` when the platform could not be reached.
        error: The ``IntegrationError`` code the request ended in; empty on success.
        tracking_id: The platform's id of the request (Webex ``trackingId``), for its support.
        duration_ms: How long the request took.
        platform: The connection whose health the request counts for (ADR 0082 point 7);
            ``None`` for one that counts for neither (a visit to a Webex page).
    """

    method: str
    path: str
    status: int
    error: str = ""
    tracking_id: str = ""
    duration_ms: int = 0
    platform: Platform | None = None


class RequestLog(Protocol):
    """Where an adapter reports every request it made (ADR 0068); never raises to the caller."""

    async def record(self, record: RequestRecord) -> None:
        """Keep ``record`` for the booking page and the audit log's chain view."""
        ...


class VideoProvider(Protocol):
    """Schedules and removes video meetings (Webex Meetings API, ADR 0017)."""

    async def create_meeting(self, request: MeetingRequest) -> MeetingRef:
        """Schedule a meeting and return its id and join link.

        Raises:
            IntegrationError: If the provider refuses or cannot be reached.
        """
        ...

    async def delete_meeting(self, meeting_id: str, host_email: str) -> None:
        """Delete a meeting; deleting one that no longer exists is not an error."""
        ...

    async def meeting_status(self, meeting_id: str, host_email: str) -> MeetingStatus:
        """Return the meeting's state, participant count and whether the host joined (ADR 0010).

        The polling fallback for webhooks that did not arrive. Aggregates only: names and
        addresses of participants never leave the adapter.

        Raises:
            IntegrationError: If the provider refuses or cannot be reached.
        """
        ...

    async def guest_access(self, subject: str, display_name: str) -> GuestAccess:
        """Mint a guest token for the call page (ADR 0123 point 6).

        The same ``subject`` always names the same guest at the provider; ``display_name``
        is what the staff member sees. Neither the token, the subject nor the name is ever
        logged, stored or put in an error.

        Raises:
            IntegrationError: If the provider refuses (``rejected_401``/``rejected_403``: the
                service app lacks the guest scopes) or cannot be reached.
        """
        ...


class IntegrationChecker(Protocol):
    """Checks a group's integration chain at the platforms (read-only; verify button)."""

    async def check_group(
        self, group: Group, peers: Sequence[Group], *, organisation: str
    ) -> list[Finding] | None:
        """Return the findings for ``group``; ``peers`` are its organisation's groups.

        ``organisation`` is the slug of the group's organisation: its own webhook addresses are
        built from it (ADR 0131 point 13).

        ``None`` when no connection reaches the group's organisation: neither the installation's
        Service App nor the organisation's own Webex or contact-center connection (ADR 0131
        step 3). Never raises for a platform problem: an unreachable or refusing platform is a
        finding.
        """
        ...


class ContactCenterDispatcher(Protocol):
    """Creates and ends tasks at one contact-center platform (ADR 0018, 0021, 0032).

    The application holds one per ``ContactCenterKind`` (``ContactCenterDispatchers``) and
    picks it by the group's routing, as it picks a ``MessageSender`` per ``ChannelKind``.

    The task is channel-independent (ADR 0121 step 6): ``ContactCenterTask`` names no platform
    field, and each adapter maps it to its own API in one place. Every adapter declares what it
    carries (interaction kinds, skills) in the ``ContactCenterCapabilities`` of its
    ``ProviderDescriptor``; the readiness of a flow and the building of a task read that
    declaration, and the adapter refuses a task outside it.
    """

    async def create_task(self, task: ContactCenterTask) -> str:
        """Create the task and return its id at the platform.

        The task's ``task_kind`` says what is created: the form (a work item) or the
        conversation (ADR 0123 point 8), which opens with the task's ``first_message``.

        Raises:
            IntegrationError: If the platform refuses or cannot be reached, or ``not_ready``
                for a task outside the adapter's declared capabilities. For a conversation:
                ``messaging_not_configured`` when the platform's messaging feature or channel is
                not set up for the organisation, ``conversation_open`` when the platform holds
                an open conversation for the appointment already. Never answered with a form.
        """
        ...

    async def append_message(
        self,
        task: ContactCenterTaskRef,
        message: ParticipantMessage,
        routing: ContactCenterRouting | None,
    ) -> None:
        """Append one participant message to a conversation task (ADR 0123 point 8).

        ``routing`` is the service's routing now: a platform may want the channel of the task
        with every message.

        ``message.message_id`` makes the append safe to retry: the same identifier twice is one
        message at the platform. Accepted does not mean delivered: the platform confirms
        through its events (step 7b).

        Raises:
            IntegrationError: ``not_ready`` for a task that is not a conversation or without a
                complete routing, ``messaging_not_configured`` as for ``create_task``, or the
                platform's refusal or unreachability.
        """
        ...

    async def end_task(self, task_id: str) -> None:
        """End the task.

        Raises:
            IntegrationError: If the platform refuses (``rejected_403`` without the scope) or
                cannot be reached.
        """
        ...

    async def mark_cancelled(
        self, task_id: str, reference: str, routing: ContactCenterRouting | None
    ) -> None:
        """Tell the agent the booking was cancelled, with the booking reference only.

        ``routing`` is the service's routing now, as for ``append_message``.

        Raises:
            IntegrationError: ``not_ready`` without a complete routing, or if the platform refuses
                or cannot be reached.
        """
        ...

    async def read_task(self, task_id: str) -> TaskSnapshot:
        """Return the task's state as the platform has it (ADR 0082 point 1).

        Only the state, the platform's status word and the time of the last change come back,
        never the task's attributes. A task the platform does not know is ``TaskState.NONE``.

        Raises:
            IntegrationError: If the platform refuses or cannot be reached.
        """
        ...


ContactCenterDispatchers = Mapping[ContactCenterKind, ContactCenterDispatcher]
"""The configured dispatcher per platform (ADR 0032 point 5); empty without a contact center."""


@dataclass(frozen=True)
class OwnConnection:
    """An organisation's own connection as the dispatch sees it (ADR 0032 point 13).

    Attributes:
        dispatcher: Its dispatcher; ``None`` while the connection cannot dispatch.
    """

    dispatcher: ContactCenterDispatcher | None


class OrganisationDispatchers(Protocol):
    """Each organisation's own dispatcher, built from its connection (ADR 0032 point 9)."""

    async def own(self, organisation_id: int, kind: ContactCenterKind) -> OwnConnection | None:
        """Return the organisation's own connection for ``kind``; ``None`` when it has none.

        ``OwnConnection.dispatcher`` is ``None`` when the connection cannot dispatch yet (another
        kind, or a secret missing): the organisation's tasks then wait (point 13).
        """
        ...


class ConnectionRegistrar(Protocol):
    """Registers an organisation's webhook address at its own platform (ADR 0032 CC-4d)."""

    async def register(self, organisation_id: int, organisation: str) -> Registration:
        """Make the platform send the organisation's events, signed with its current secret."""
        ...


class ProvisioningWriter(Protocol):
    """Creates and deletes objects in one organisation's tenant (ADR 0132 steps 2 to 4).

    *Apply* creates through it, *Remove* exports a flow and deletes; nothing is ever changed. A
    token the platform refuses is refreshed once and the call repeated.
    """

    async def create(
        self,
        item: Wanted,
        ids: Mapping[tuple[ObjectKind, str], str],
        values: ProvisioningValues,
    ) -> str:
        """Create ``item`` and return the platform's id.

        ``ids`` holds the platform's id of every wanted object that is there, by kind and wanted
        name; each of ``item.needs`` is in it.

        Raises:
            IntegrationError: When the platform refuses; ``reason`` is the platform's own,
                without the webhook values an asset carries.
        """
        ...

    async def export_flow(self, platform_id: str) -> str:
        """Return the latest document of the flow ``platform_id`` as JSON text, to download.

        Raises:
            IntegrationError: When the platform refuses or answers no document.
        """
        ...

    async def delete(self, kind: ObjectKind, platform_id: str) -> None:
        """Delete the object ``platform_id`` of ``kind``.

        Raises:
            IntegrationError: When the platform refuses, for one that another object still
                uses, say; ``ambiguous`` when it answers that it does not know the object, which
                the tenant read again settles.
        """
        ...


class ContactCenterProvisioning(Protocol):
    """What a platform needs for an organisation's groups, and what its tenant holds (ADR 0132).

    *Plan* (step 1) only reads: ``inventory`` lists the tenant's configuration with the
    organisation's own connection. *Apply* (step 2) creates through ``writer``.
    """

    def supports(self, kind: ContactCenterKind) -> bool:
        """Whether this adapter provisions connections of platform ``kind``."""
        ...

    def wanted(
        self, prefix: str, groups: Sequence[GroupNeeds], skill_codes: Sequence[str]
    ) -> tuple[Wanted, ...]:
        """Return the objects ``groups`` need on the platform, named with ``prefix``."""
        ...

    async def inventory(self, organisation_id: int) -> Inventory | None:
        """Return what the organisation's tenant holds; ``None`` when no token can be had.

        A refused token is refreshed once and the tenant read again.

        Raises:
            IntegrationError: When the tenant cannot be reached or refuses the token.
        """
        ...

    async def writer(self, organisation_id: int, organisation: str) -> ProvisioningWriter | None:
        """Return what creates objects in the organisation's tenant; ``None`` without tokens.

        Raises:
            IntegrationError: When the tenant cannot be reached or refuses the token.
        """
        ...


class OrganisationVideo(Protocol):
    """Each organisation's own meetings, through its Webex connection (ADR 0131 point 2)."""

    async def video(self, organisation_id: int) -> VideoProvider | None:
        """Return the organisation's own meetings; ``None`` without a complete connection."""
        ...


class OrganisationConnections(Protocol):
    """Dispatch, registration and meetings through each organisation's own connection.

    One adapter does all three (``OrganisationWxcc``); ``DispatcherChoice`` sees it as
    ``OrganisationDispatchers``, the connection service as ``ConnectionRegistrar`` and
    ``VideoChoice`` as ``OrganisationVideo`` (ADR 0032, ADR 0131).
    """

    async def own(self, organisation_id: int, kind: ContactCenterKind) -> OwnConnection | None:
        """Return the organisation's own connection for ``kind`` (``OrganisationDispatchers``)."""
        ...

    async def register(self, organisation_id: int, organisation: str) -> Registration:
        """Register the organisation's webhook address at its platform (``ConnectionRegistrar``)."""
        ...

    async def video(self, organisation_id: int) -> VideoProvider | None:
        """Return the organisation's own meetings (``OrganisationVideo``)."""
        ...


class WebexConnections(Protocol):
    """The organisations' own Webex connections, sealed and write-only (ADR 0131 point 1).

    The domain sees only ``WebexConnection``: never a secret. The secrets and the access tokens
    are read by the adapters that sign in with them; the secret of the connection's webhook
    address (point 7) is made inside the adapter and read only by the gate and the registrar.
    """

    async def get(self, organisation_id: int) -> WebexConnection | None:
        """Return the organisation's connection without its secrets, or ``None``."""
        ...

    async def save(
        self, organisation_id: int, change: WebexConnectionChange, now: datetime
    ) -> None:
        """Store the connection; a ``None`` secret keeps the stored one."""
        ...

    async def delete(self, organisation_id: int) -> None:
        """Remove the organisation's connection, its secrets and its access tokens."""
        ...

    async def move_plan(self, organisation_id: int) -> MovePlan:
        """Return what the start-up move does for the organisation (ADR 0131 point 3)."""
        ...

    async def move(self, organisation_id: int, plan: MovePlan, now: datetime) -> None:
        """Carry out ``plan``: for ``MAKE`` copy the tokens and the OAuth fields, then mark.

        Every step writes only what is missing, so a run that stops half-way is finished by the
        next; the contact-center record keeps its copy for one minor.
        """
        ...

    async def webhook_secrets(self, organisation_id: int) -> WebhookSecrets | None:
        """Return the secrets the organisation's webhook address verifies under, or ``None``.

        For the gate only (point 7): ``None`` without a connection or before its secret is made.
        """
        ...

    async def ensure_webhook_secret(self, organisation_id: int, now: datetime) -> bool:
        """Make the webhook secret of a connection that has none; ``False`` without a connection.

        A connection made by the start-up move, or saved before its address existed, has none.
        """
        ...

    async def rotate_webhook_secret(self, organisation_id: int, now: datetime) -> bool:
        """Replace the webhook secret; the one before keeps verifying for the overlap.

        ``False`` without a connection. As for the contact center (ADR 0124 point 8,
        ``app.domain.webhook_secrets.rotated`` is the rule).
        """
        ...

    async def set_inbound_enabled(self, organisation_id: int, enabled: bool, now: datetime) -> None:
        """Pause or resume the connection's address (ADR 0124 point 9); nothing else changes."""
        ...

    async def drop_expired_previous(
        self, organisation_ids: Sequence[int], now: datetime, overlap: timedelta
    ) -> int:
        """Remove the previous secrets whose overlap has ended at ``now``; return how many went."""
        ...


class OrganisationWebhooks(Protocol):
    """Registers an organisation's own webhooks at the video platform (ADR 0131 point 8).

    It creates and updates registrations at the organisation's own address only, with its own
    connection: it never deletes one and never touches a registration at another address.
    """

    async def register_meetings(
        self, organisation_id: int, organisation: str, hosts: Sequence[str]
    ) -> Registration:
        """Register the video platform's webhooks of ``hosts`` at the organisation's address.

        The missing ones are made and the existing ones given the current secret in place, so
        a registration also heals webhooks that still sign with an older secret. Returns
        ``NOT_READY`` when there is nothing to register with or for (no complete connection, no
        secret, no host account), ``REFUSED`` when the platform refused one, ``FAILED`` when it
        could not be reached.
        """
        ...


class ContactCenterConnections(Protocol):
    """The organisations' contact-center connections, sealed and write-only (ADR 0032 point 9).

    The domain sees only ``OrganisationConnection``: never a secret. The webhook secret is
    generated inside the adapter and read only by the webhook route and the dispatcher.
    """

    async def get(self, organisation_id: int) -> OrganisationConnection | None:
        """Return the organisation's connection without its secrets, or ``None``."""
        ...

    async def save(self, organisation_id: int, change: ConnectionChange, now: datetime) -> None:
        """Store the connection; a ``None`` secret keeps the stored one."""
        ...

    async def rotate_webhook_secret(self, organisation_id: int, now: datetime) -> None:
        """Generate a new webhook secret for an existing connection.

        The secret that was current is kept, sealed, as the previous one and the one before it is
        removed (ADR 0124 point 8; ``app.domain.webhook_secrets.rotated`` is the rule).
        """
        ...

    async def drop_expired_previous(
        self, organisation_ids: Sequence[int], now: datetime, overlap: timedelta
    ) -> int:
        """Remove the previous secrets whose overlap has ended at ``now``; return how many went."""
        ...

    async def set_inbound_enabled(self, organisation_id: int, enabled: bool, now: datetime) -> None:
        """Pause or resume the address of an existing connection; nothing else of it changes."""
        ...

    async def set_registration(
        self, organisation_id: int, state: Registration | None, now: datetime
    ) -> None:
        """Remember what the last registration came to, or ``None`` once it succeeded.

        Only that field of an existing connection changes (ADR 0124 point 8).
        """
        ...

    async def delete(self, organisation_id: int) -> None:
        """Remove the organisation's connection and its secrets."""
        ...

    async def paused(self, organisation_ids: Sequence[int]) -> dict[int, ContactCenterKind]:
        """Return, of ``organisation_ids``, those whose address is paused, with their platform.

        One read for all of them (ADR 0124 point 9, for the status screens).
        """
        ...

    async def webhook_secret(self, organisation_id: int, kind: ContactCenterKind) -> str | None:
        """Return the webhook secret when the organisation is connected to ``kind``; else ``None``.

        For the webhook gate and the dispatcher only (ADR 0032 point 10); never shown.
        """
        ...

    async def webhook_secrets(
        self, organisation_id: int, kind: ContactCenterKind
    ) -> WebhookSecrets | None:
        """Return the current and previous webhook secret with the time of the rotation.

        As ``webhook_secret``, for the webhook gate (ADR 0124 point 8); never shown.
        """
        ...

    async def make_message_secret(self, organisation_id: int, now: datetime) -> str | None:
        """Make the secret of the message address and return it, the one time it is shown.

        ``None`` without a connection. The secret that was current becomes the previous one for
        the overlap (ADR 0124 points 8 and 15).
        """
        ...

    async def message_secrets(
        self, organisation_id: int, kind: ContactCenterKind
    ) -> WebhookSecrets | None:
        """Return the current and previous secret of the message address; ``None`` without one.

        For the webhook gate (ADR 0124 point 15); never shown again.
        """
        ...


class SecretStore(Protocol):
    """A store of secret objects the superuser connected, one adapter per kind (ADR 0134).

    It fetches one object and knows nothing of our fields: choosing the attribute is the
    domain's (``app.domain.secret_references``). It never returns the store's own error text.
    """

    async def read_object(
        self,
        connection: StoreConnection,
        path: str,
        version: int | None,
        attributes: Collection[str],
    ) -> Mapping[str, Secret]:
        """Return the wanted attributes of the object at ``path`` under the connection's mount.

        Args:
            connection: Which store, and where its mount is.
            path: The path composed by ``StoreConnection.path_for``.
            version: A pinned version, or ``None`` for the latest.
            attributes: The attributes wanted; the others are dropped at once.

        Raises:
            SecretStoreError: ``not_found``, ``forbidden``, ``unreachable`` or ``malformed``
                (an attribute that is not text, or an answer that is too large). A wanted
                attribute that is absent is not an error here: it is left out of the answer.
        """
        ...


class ProbeRegistry(Protocol):
    """Remembers the probe work item of a group check and the events it got (ADR 0082).

    The group check creates a work item with kind ``probe`` and waits for its ``task:new``
    and ``task:ended`` events on the webhook. The webhook handler asks the registry whether
    an unknown task id is the open probe and notes the event; the check polls the events.
    """

    async def open(self, task_id: str, at: datetime) -> None:
        """Start waiting for the events of probe ``task_id``; replaces an earlier probe."""
        ...

    async def note(self, task_id: str, kind: EventKind, at: datetime) -> bool:
        """Note an event of ``task_id`` if it is the open probe; return whether it was."""
        ...

    async def events(self, task_id: str) -> tuple[EventKind, ...]:
        """Return the events noted for ``task_id``, in order; empty for another task."""
        ...


class ReleaseSource(Protocol):
    """Where the published releases are looked up (GitHub releases, ADR 0029, 0067)."""

    async def listing(self) -> list[ListedRelease]:
        """Return the newest published releases and candidates with their notes.

        Drafts and anything that is no version are left out. Empty when there is none.

        Raises:
            IntegrationError: If the source refuses or cannot be reached.
        """
        ...

    async def support(self) -> tuple[SupportLine, ...] | None:
        """Return the lines of ``support.json`` (ADR 0116 point 9); ``None`` when there is none.

        An index that does not parse counts as none.

        Raises:
            IntegrationError: If the source refuses or cannot be reached.
        """
        ...


class CertificateProbe(Protocol):
    """Performs a TLS handshake with a server and reads the certificate it presents (ADR 0064)."""

    async def probe(self, host: str, port: int) -> ProbeResult:
        """Connect to ``host:port``, verify the chain against the host's CA bundle, read the leaf.

        Never raises: a failed connection or handshake is a result with an error code.
        """
        ...


class InstanceProbe(Protocol):
    """Asks the public address for ``/api/v1/instance`` like a participant's browser (ADR 0086)."""

    async def probe(self, url: str, nonce: str) -> InstanceReply:
        """Request ``{url}/api/v1/instance?probe={nonce}`` without following a redirect.

        Never raises: a failed request is a reply with an error code.
        """
        ...


class MailDomainResolver(Protocol):
    """Looks up the TXT records of a DNS name, for the sender domain check (ADR 0073)."""

    async def txt_records(self, name: str) -> tuple[str, ...] | None:
        """Return the TXT records of ``name`` (``()`` when it has none).

        Returns ``None`` when the lookup failed (timeout, no resolver); never raises.
        """
        ...


class PemReader(Protocol):
    """Parses an uploaded certificate chain or private key (ADR 0070)."""

    def read_chain(self, chain: bytes) -> ParsedChain:
        """Return the leaf's public data, fingerprint, public key and the normalised chain.

        Raises:
            DomainError: ``tls_certificate_unreadable`` (field ``chain``).
        """
        ...

    def read_key(self, key: bytes) -> ParsedKey:
        """Return the normalised key and its public key; the caller hands it to the volume.

        Raises:
            DomainError: ``tls_certificate_unreadable`` (field ``key``).
        """
        ...


class CertificateVolume(Protocol):
    """The directory shared with the proxy: the key lives here and nowhere else (ADR 0070).

    ``privkey.pem`` is the key the proxy serves with, ``pending.key``/``pending.csr`` a key
    waiting for its certificate, ``fullchain.pem`` and ``serial`` the served pair. Reading
    and publishing never raise; making or importing a key raises when the volume cannot be
    written, because the superuser must hear that.
    """

    def keys(self) -> HostKeys:
        """Return the public keys on this host and the pending request."""
        ...

    def generate_pending(self, host: str) -> str:
        """Make a new key and a signing request for ``host``; return the request (PEM).

        Raises:
            DomainError: ``tls_volume_unwritable``.
        """
        ...

    def promote_pending(self) -> None:
        """Make the pending key the served one (its chain was uploaded)."""
        ...

    def import_key(self, key_pem: str) -> None:
        """Write an imported key as the served one, dropping any pending request.

        Raises:
            DomainError: ``tls_volume_unwritable``.
        """
        ...

    def publish(self, chain_pem: str, fingerprint: str) -> None:
        """Write the chain and, last, the serial, so the proxy serves the pair."""
        ...

    def withdraw(self) -> None:
        """Remove the serial and the chain, so the proxy falls back to ACME; the key stays."""
        ...


class ProxyVolume(Protocol):
    """The two files the portal and the bundled proxy exchange (ADR 0129 step 2).

    Web writes the proxy's settings document next to the certificate pair (``portal-certs``);
    the proxy writes its report on a volume of its own (``proxy-status``) that web only reads.
    Neither call raises: a volume that cannot be written or read is logged by the exception's
    type, the proxy keeps what it had, and the page says it has no report.
    """

    def write_document(self, text: str) -> None:
        """Replace the settings document, through a temporary name and a rename."""
        ...

    def read_report(self) -> str | None:
        """Return the proxy's report as written, or ``None`` when there is none."""
        ...


class ProxyLog(Protocol):
    """The bundled proxy's own log lines on its volume, read only (ADR 0129 step 3).

    The lines are the proxy's text, not ours: callers pass them through
    ``app.domain.proxy_log.parse_lines``, which keeps four masked fields. Neither call raises:
    a file that cannot be read gives no lines and is logged by the exception's type.
    """

    def read_new(self) -> list[str]:
        """Return the whole lines written since the last call; none on the first call."""
        ...

    def tail(self, count: int) -> list[str]:
        """Return the last ``count`` whole lines, oldest first."""
        ...


class IdentityProvider(Protocol):
    """The admin portal's identity provider (OIDC; PingFederate in production, ADR 0013)."""

    async def start_login(
        self, redirect_uri: str, *, fresh: bool = False, login_hint: str | None = None
    ) -> LoginStart:
        """Prepare an authorisation request with fresh ``state``, ``nonce`` and PKCE.

        ``fresh`` asks the provider to authenticate again instead of single sign-on (the dry
        run of a new login mapping, ADR 0042 §8).
        """
        ...

    async def finish_login(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
        nonce: str,
        authenticated_after: datetime | None = None,
    ) -> LoginClaims:
        """Exchange the code, verify the ID token and return what it says about the admin.

        The claims are extracted, not interpreted: ``app.domain.entitlements.resolve`` turns
        them into a ``Principal`` with the directory (ADR 0049). With ``authenticated_after``
        the login must be a real one, made at or after that moment (ADR 0158); the same holds
        for the trial and the organisation login.

        Raises:
            IdentityError: If the exchange or any token check fails; ``login_not_proven`` when
                the provider does not report a login made at or after ``authenticated_after``.
        """
        ...

    async def finish_trial_login(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
        nonce: str,
        trial: Mapping[str, str],
        authenticated_after: datetime | None = None,
    ) -> tuple[LoginClaims, LoginClaims]:
        """Like ``finish_login``, and also extract the same claims with the ``trial`` mapping.

        Returns what the current mapping and the proposed one make of the ID token; the
        token itself is never returned or stored.

        Raises:
            IdentityError: If the exchange or any token check fails.
        """
        ...

    async def finish_test_login(
        self, *, code: str, redirect_uri: str, code_verifier: str, nonce: str
    ) -> LoginTestReport:
        """Like ``finish_login``, and also report which claims arrived (ADR 0083 point 9).

        Raises:
            IdentityError: If the exchange or any token check fails.
        """
        ...

    async def finish_organisation_login(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
        nonce: str,
        response_issuer: str | None,
        authenticated_after: datetime | None = None,
    ) -> "OrganisationLogin":
        """Complete a login through an organisation provider (ADR 0083 points 14 and 15).

        ``response_issuer`` is the ``iss`` parameter of the authorisation response (RFC
        9207): when sent it must equal the provider's issuer, and when the provider announces
        it, it must be sent.

        Raises:
            IdentityError: As ``finish_login``, and ``issuer_mismatch``.
        """
        ...

    async def logout_url(self, post_logout_redirect_uri: str) -> str | None:
        """Return where to end the session at the provider, or ``None`` if it has no logout.

        Without this, the provider's single sign-on would log the admin straight back in.
        """
        ...


class StaffDirectory(Protocol):
    """An identity provider that also keeps the admin staff, which the portal may manage.

    Optional capability of the provider the platform owns (ADR 0095): only the bundled
    Keycloak implements it, through its admin REST API. A provider without it keeps the
    read-only Staff screen. Every method raises ``DirectoryError`` with a code; the code
    carries no personal data and nothing the provider said.
    """

    async def reachable(self) -> bool:
        """Return whether the directory answers with the service account's credentials."""
        ...

    async def list_users(self) -> list[DirectoryUser]:
        """Return every person the provider holds."""
        ...

    async def get_user(self, user_id: str) -> DirectoryUser | None:
        """Return one person by the provider's id, or ``None``."""
        ...

    async def address_taken(self, address: str) -> bool:
        """Return whether a person holds exactly this e-mail address."""
        ...

    async def user_name_taken(self, username: str) -> bool:
        """Return whether a person with exactly this user name exists (ADR 0106 point 6)."""
        ...

    async def create_user(self, new: NewStaffMember, values: Collection[str]) -> DirectoryUser:
        """Create a person without a password; the invitation link sets it.

        The entitlement claim ``values`` are part of the same call, so an account that this
        application made never exists without its rights.

        Raises:
            DirectoryError: With code ``conflict`` when the address is already in use.
        """
        ...

    async def set_entitlements(self, user_id: str, values: Collection[str]) -> None:
        """Replace the person's entitlement claim values (ADR 0049)."""
        ...

    async def set_enabled(self, user_id: str, enabled: bool) -> None:
        """Enable or disable the person; a disabled person cannot log in."""
        ...

    async def set_email(self, user_id: str, email: str) -> None:
        """Replace the person's address and hold it as unconfirmed; the user name stays.

        Raises:
            DirectoryError: With code ``conflict`` when someone else has the address.
        """
        ...

    async def send_actions_email(
        self, user_id: str, actions: Collection[StaffAction], lifespan_seconds: int
    ) -> None:
        """Mail the person a link that asks for ``actions``, valid for ``lifespan_seconds``."""
        ...


class Transaction(Protocol):
    """Everything the domain reads and writes within one database transaction.

    Every ``list_*`` method takes a ``Scope`` and returns only what it covers (ADR 0014); a
    test enforces this for new methods. Every method that takes an object id from a caller takes
    a ``Scope`` too and filters by it in SQL: an id outside it behaves like a missing one (the
    methods of skills, pools, flows and grants of ADR 0121 follow this; ``flow_revision`` is the
    one exception and says why). The save, archive, publish, discard and set methods of those
    objects rely on the immediate write lock of ``locked()`` for their uniqueness pre-checks and
    must not be called from a ``read()`` transaction; nothing in the unit of work stops them.

    Slots (ADR 0122): a slot may draw on a counted pool (``Slot.capacity_pool_id``). The agenda
    and shortfall queries are the service's *own staffing* and see legacy slots only; lists of
    bookings and the gates that ask "does this group have any" are the *group's* and see every
    booking. A caller that acts on a booking whatever supplies its place (an emergency closure)
    says so with ``include_pool``. ``get_pool_commitments(pool_id, ...)`` and ``get_pool_slot``
    carry no scope: the pool id must come from a flow of the service, never from request input.
    """

    async def list_groups(self, scope: Scope, *, archived: bool = False) -> list[GroupSummary]:
        """Return the groups inside ``scope``, ordered by organisation and name.

        ``archived`` lists the archived groups instead of the ones in use (ADR 0084).
        """
        ...

    async def save_group_check(self, check: GroupCheck) -> None:
        """Store the latest integration check of a group, replacing the previous one."""
        ...

    async def get_group_check(self, group_id: int) -> GroupCheck | None:
        """Return the latest integration check of a group, if any."""
        ...

    async def get_group_summary(self, slug: str) -> GroupSummary | None:
        """Return one group with its organisation, for an authorisation decision."""
        ...

    async def add_audit_event(self, event: AuditEvent) -> None:
        """Store an audit event."""
        ...

    async def list_audit_events(
        self, scope: Scope, limit: int = 100, narrow: AuditFilter | None = None
    ) -> list[AuditEntry]:
        """Return the newest audit events about organisations and groups inside ``scope``.

        ``narrow`` only ever narrows further; it never widens the scope. Each entry carries
        the actor's display name from their ``StaffMember`` record, if any.
        """
        ...

    async def delete_audit_events(
        self, category: Category, before: datetime, action: str | None = None
    ) -> int:
        """Delete the events of ``category`` older than ``before``; return how many (ADR 0040).

        With ``action`` only the events with that action go (the request events, ADR 0068).
        """
        ...

    async def active_diagnostic_modes(self, now: datetime) -> list[DiagnosticMode]:
        """Return the diagnostic modes that have not ended at ``now`` (ADR 0040)."""
        ...

    async def save_diagnostic_mode(self, mode: DiagnosticMode) -> None:
        """Start ``mode``, replacing any mode for the same target."""
        ...

    async def end_diagnostic_mode(
        self, organisation: str, group: str | None, now: datetime
    ) -> bool:
        """End the mode of one target; return whether one was active."""
        ...

    async def end_all_diagnostic_modes(self, now: datetime) -> int:
        """End every active mode; return how many."""
        ...

    async def get_staff(self, subject: str) -> StaffMember | None:
        """Return the staff record of ``subject`` with all its memberships (ADR 0046)."""
        ...

    async def save_staff(self, member: StaffMember) -> None:
        """Create or replace the staff record of ``member.subject`` and its memberships."""
        ...

    async def set_staff_status(self, subject: str, status: StaffStatus, at: datetime) -> None:
        """Set the status of ``subject`` (suspended or active again); unknown ones are ignored."""
        ...

    async def get_staff_by_id(self, staff_id: int) -> StaffMember | None:
        """Return the staff record with this row id, or ``None``.

        One read by the primary key; the call page's name lookup uses it (ADR 0123 step 5c).
        """
        ...

    async def set_staff_screen_name(self, subject: str, screen_name: str | None) -> bool:
        """Set or clear (``None``) the screen name of ``subject`` (ADR 0123 step 5c).

        Returns ``False`` when ``subject`` has no staff record or the record is erased (an erased
        record keeps no name); nothing is written then.
        """
        ...

    async def get_overview_layout(self, subject: str) -> tuple[str, ...] | None:
        """Return the own overview layout of ``subject`` (ADR 0096), or ``None`` without one."""
        ...

    async def save_overview_layout(
        self, subject: str, keys: tuple[str, ...] | None, at: datetime
    ) -> bool:
        """Store ``keys`` as ``subject``'s overview layout; ``None`` deletes it.

        Returns ``False`` when ``subject`` has no staff record (nothing is stored then).
        """
        ...

    async def erase_staff(self, subject: str, at: datetime) -> None:
        """Erase the record of ``subject`` (ADR 0046 point 9); the subject and times stay.

        The name, roles, memberships, refused values and the own overview layout (ADR 0096)
        go and the status becomes ``erased``;
        an unknown or already erased subject is ignored, so the retention job can run twice.
        """
        ...

    async def add_admin_session(self, session: AdminSession) -> None:
        """Store a new admin session (ADR 0098); only the hash of its reference is kept."""
        ...

    async def get_admin_session(self, id_hash: str) -> AdminSession | None:
        """Return the session with this reference hash, ended or not, or ``None``."""
        ...

    async def active_admin_sessions_of(self, subject: str) -> list[AdminSession]:
        """Return the sessions of ``subject`` that have not ended, oldest ``last_seen_at`` first."""
        ...

    async def end_admin_session(self, id_hash: str, reason: EndReason, at: datetime) -> bool:
        """End a live session; return whether one was ended (unknown or ended: ``False``)."""
        ...

    async def touch_admin_session(self, id_hash: str, at: datetime) -> None:
        """Write the latest activity of a live session."""
        ...

    async def end_all_admin_sessions(self, reason: EndReason, at: datetime) -> int:
        """End every live session with ``reason``; return how many (ADR 0098 point 9c)."""
        ...

    async def end_admin_sessions_of(
        self, subject: str, reason: EndReason, at: datetime, keep: str | None = None
    ) -> int:
        """End the live sessions of ``subject`` except the one with hash ``keep``; return how many.

        For a person ending their other sessions and an administrator ending all of a
        person's (ADR 0098 point 9a and 9b).
        """
        ...

    async def delete_admin_sessions(self, login_before: datetime) -> int:
        """Delete the sessions that ended or whose login lies before ``login_before``.

        Return how many rows went (ADR 0098 point 11).
        """
        ...

    async def get_booking_id_by_public_ref(self, public_ref: str) -> int | None:
        """Return the id of the booking named by ``public_ref`` (ADR 0093), or ``None``."""
        ...

    async def add_link_session(self, value_hash: str, now: datetime, expires_at: datetime) -> int:
        """Store a new participant link session (only the hash of its value) and return its id."""
        ...

    async def get_link_session(self, value_hash: str) -> LinkSession | None:
        """Return the session with this value hash, lapsed or not, with its bookings."""
        ...

    async def touch_link_session(
        self, session_id: int, now: datetime, expires_at: datetime
    ) -> None:
        """Record a use of the session and push its end to ``expires_at``."""
        ...

    async def add_booking_to_link_session(
        self, session_id: int, booking_id: int, now: datetime
    ) -> None:
        """Let the session hold the booking (no effect when it already does)."""
        ...

    async def remove_booking_from_link_session(self, session_id: int, booking_id: int) -> None:
        """Take the booking out of the session."""
        ...

    async def delete_link_session(self, session_id: int) -> None:
        """Delete one session and the list of its bookings."""
        ...

    async def delete_lapsed_link_sessions(self, now: datetime) -> int:
        """Delete the sessions that lapsed before ``now``; return how many went."""
        ...

    async def set_staff_seen(self, subject: str, at: datetime) -> None:
        """Record the latest request of ``subject``; unknown subjects are ignored."""
        ...

    async def set_staff_logout(self, subject: str, at: datetime) -> None:
        """Record the latest logout of ``subject``; unknown subjects are ignored."""
        ...

    async def count_staff(self, scope: Scope, narrow: StaffFilter) -> int:
        """Return how many people ``list_staff`` would return, without loading them."""
        ...

    async def list_staff(self, scope: Scope, narrow: StaffFilter) -> list[StaffMember]:
        """Return the staff ``scope`` may see (``app.domain.staff.visible``), by name.

        ``narrow`` only ever narrows further. Each member carries all memberships and
        refusals; the caller hides those outside the scope.
        """
        ...

    async def get_directory(self) -> Directory:
        """Return the role keys, organisations and groups a claim value can name (ADR 0049)."""
        ...

    async def list_grant_holders(self, scope: Scope) -> list[GrantHolders]:
        """Return, per grant on an organisation in ``scope``, how many people last held it."""
        ...

    async def list_refused_entitlements(
        self, scope: Scope, since: datetime
    ) -> list[RefusedEntitlement]:
        """Return the refused values received since ``since``, newest first.

        Only those naming an organisation in ``scope``; every one for the superuser's scope.
        """
        ...

    async def get_group(self, slug: str) -> Group | None:
        """Return the group with ``slug``."""
        ...

    async def get_group_by_id(self, group_id: int) -> Group | None:
        """Return the group with ``group_id``."""
        ...

    async def get_form(self, group_id: int) -> FormDefinition:
        """Return the custom fields of the group's booking form, active and retired (ADR 0055).

        A group without custom fields has an empty form at version 1.
        """
        ...

    async def save_form(self, group_id: int, form: FormDefinition) -> None:
        """Store the group's form as a whole: its version, active and retired fields in order."""
        ...

    async def raise_answers_to_pii(self, group_id: int, key: str) -> int:
        """Make field ``key`` count as PII in every stored answer of the group; return how many.

        Called when a field is raised to ``pii`` or retired (ADR 0055 point 4).
        """
        ...

    async def get_schedule(
        self, group_id: int, first_day: date, last_day: date
    ) -> tuple[list[ScheduleRule], list[ScheduleOverride]]:
        """Return all rules of the group and its overrides between the two dates."""
        ...

    async def list_organisations(self, scope: Scope) -> list[Organisation]:
        """Return the organisations inside ``scope``, ordered by slug."""
        ...

    async def get_organisation(self, slug: str) -> Organisation | None:
        """Return the organisation with ``slug``, with its branding."""
        ...

    async def get_organisation_by_id(self, organisation_id: int) -> Organisation | None:
        """Return the organisation with ``organisation_id``, with its branding."""
        ...

    async def add_organisation(self, organisation: Organisation) -> Organisation:
        """Insert an organisation (default branding) and return it with its ID."""
        ...

    async def count_groups(self, organisation_id: int) -> int:
        """Return how many groups the organisation has, archived ones included (ADR 0084)."""
        ...

    async def count_api_clients(self, organisation_id: int) -> int:
        """Return how many API clients belong to the organisation (ADR 0084)."""
        ...

    async def delete_organisation(self, organisation_id: int) -> None:
        """Erase the organisation's row; branding, channels, texts and settings go with it."""
        ...

    async def save_organisation(self, organisation: Organisation) -> None:
        """Store name and default locale; slug and branding are left alone."""
        ...

    async def save_branding(self, organisation_id: int, branding: Branding) -> None:
        """Store name, accent, theme and header style (logo and fonts have their own calls)."""
        ...

    async def get_logo(self, organisation_slug: str) -> Logo | None:
        """Return the organisation's logo, if it has one."""
        ...

    async def save_logo(self, organisation_id: int, logo: Logo | None) -> None:
        """Store or, with ``None``, remove the organisation's logo."""
        ...

    async def get_font(self, organisation_slug: str, role: FontRole) -> FontFile | None:
        """Return the organisation's font of ``role``, if it has one."""
        ...

    async def save_font(self, organisation_id: int, role: FontRole, font: FontFile | None) -> None:
        """Store or, with ``None``, remove the organisation's font of ``role``."""
        ...

    async def get_instruction_file(
        self, organisation_slug: str, locale: str, kind: InstructionKind
    ) -> InstructionFile | None:
        """Return the organisation's instruction file of ``kind`` in ``locale`` (ADR 0136)."""
        ...

    async def get_instruction_ref(
        self, organisation_slug: str, locale: str, kind: InstructionKind
    ) -> InstructionRef | None:
        """Return the type, digest and size of one instruction file without its bytes."""
        ...

    async def read_instruction_range(
        self,
        organisation_slug: str,
        locale: str,
        kind: InstructionKind,
        digest: str,
        first: int,
        last: int,
    ) -> bytes:
        """Return bytes ``first`` to ``last`` (inclusive) of the file with this ``digest``.

        Empty when the file was replaced meanwhile, so one address never serves two files.
        """
        ...

    async def instruction_refs(self, organisation_slug: str) -> tuple[InstructionRef, ...]:
        """Return the references of the organisation's instruction files, by language and kind."""
        ...

    async def save_instruction_file(self, organisation_id: int, file: InstructionFile) -> None:
        """Store the instruction file, replacing the one of its language and kind."""
        ...

    async def remove_instruction_file(
        self, organisation_id: int, locale: str, kind: InstructionKind
    ) -> bool:
        """Remove the instruction file of ``kind`` in ``locale``; ``False`` when there was none."""
        ...

    async def get_contact_block(self, organisation_id: int) -> ContactBlock | None:
        """Return the organisation's default contact block (ADR 0037), if it has one."""
        ...

    async def save_contact_block(self, organisation_id: int, block: ContactBlock | None) -> None:
        """Store or, with ``None``, remove the organisation's default contact block."""
        ...

    async def get_allowed_origins(self, organisation_id: int) -> AllowedOrigins:
        """Return the websites allowed to embed the organisation's groups (ADR 0035)."""
        ...

    async def save_allowed_origins(self, organisation_id: int, allowed: AllowedOrigins) -> None:
        """Replace the organisation's allowed origins; an empty list removes them all."""
        ...

    async def get_group_contact_block(self, group_id: int) -> ContactBlock | None:
        """Return the group's own contact block (ADR 0037 §2), if it has one."""
        ...

    async def save_group_contact_block(self, group_id: int, block: ContactBlock | None) -> None:
        """Store or, with ``None``, remove the group's own contact block."""
        ...

    async def fallback_bookings(self, group_id: int, after: datetime) -> list[Booking]:
        """Return the group's active fallback bookings starting after ``after``, without a task.

        These are in the own queue as a fallback (ADR 0082 point 11); used when it ends.
        """
        ...

    async def save_group_fallback(self, group_id: int, since: datetime | None) -> None:
        """Store since when the whole group is in fallback, or ``None`` (ADR 0082 point 11).

        Its own write: saving the settings never touches this state.
        """
        ...

    async def save_group_routing(self, group_id: int, routing: GroupRouting) -> None:
        """Store the group's subjects, routing attributes and mapping (ADR 0081).

        Its own write, so saving the other settings never touches the routing.
        """
        ...

    async def add_group(self, group: Group) -> Group:
        """Store a new group and return it with its id; the slug must be free."""
        ...

    async def save_group(self, group: Group) -> None:
        """Store the changed settings of an existing group (its slug never changes)."""
        ...

    async def erasable_groups(self, archived_before: datetime) -> list[Group]:
        """Return the archived groups the worker may erase (ADR 0084 step 3).

        Archived at or before ``archived_before``, and referred to by no booking,
        closure, shortfall acceptance or API client any more.
        """
        ...

    async def delete_group(self, group_id: int) -> None:
        """Erase the group's slots and row; its settings, texts, staffing and rules go with it."""
        ...

    async def count_future_bookings(self, group_id: int, now: datetime) -> int:
        """Return how many confirmed bookings of the group start after ``now``."""
        ...

    async def count_meetings_elsewhere(
        self, organisation_id: int, connection: int | None, now: datetime
    ) -> int:
        """Return how many of the organisation's upcoming meetings another connection made.

        Bookings that hold a place, start after ``now`` and have a meeting whose
        ``video_connection`` is not ``connection`` (ADR 0131 point 6).
        """
        ...

    async def get_schedule_items(
        self, group_id: int, from_day: date | None = None
    ) -> tuple[list[ScheduleRule], list[ScheduleOverride]]:
        """Return the group's rules and overrides (from ``from_day`` on), each with its id."""
        ...

    async def add_schedule_rule(self, group_id: int, rule: ScheduleRule) -> int:
        """Store a rule (window with its agent count and label) for the group; return its id."""
        ...

    async def update_schedule_rule(self, group_id: int, rule_id: int, rule: ScheduleRule) -> bool:
        """Replace the group's rule ``rule_id``; ``False`` if the group has no such rule."""
        ...

    async def delete_schedule_rule(self, group_id: int, rule_id: int) -> bool:
        """Delete the group's rule ``rule_id``; ``False`` if the group has no such rule."""
        ...

    async def add_schedule_override(self, group_id: int, override: ScheduleOverride) -> int:
        """Store an override for the group and return its id."""
        ...

    async def update_schedule_override(
        self, group_id: int, override_id: int, override: ScheduleOverride
    ) -> bool:
        """Replace the group's exception ``override_id`` (ADR 0084 step 5); ``False`` if unknown."""
        ...

    async def delete_schedule_override(self, group_id: int, override_id: int) -> bool:
        """Delete the group's override ``override_id``; ``False`` if it has no such override."""
        ...

    async def get_holiday_calendars(self) -> list[HolidayCalendar]:
        """Return every holiday calendar, by name.

        Calendars are global reference data (``holidays.manage`` is a global permission,
        ADR 0025): every admin who chooses calendars sees all of them, so there is no scope.
        """
        ...

    async def get_holiday_calendar(self, slug: str) -> HolidayCalendar | None:
        """Return the holiday calendar with ``slug``."""
        ...

    async def add_holiday_calendar(self, calendar: HolidayCalendar) -> HolidayCalendar:
        """Store a new calendar and return it with its id; the slug must be free."""
        ...

    async def save_holiday_calendar(self, calendar: HolidayCalendar) -> None:
        """Store the name of an existing calendar; the slug never changes (ADR 0084 step 5)."""
        ...

    async def delete_holiday_calendar(self, calendar_id: int) -> None:
        """Delete the calendar and its holidays (the caller checks it is not in use)."""
        ...

    async def count_holiday_calendar_users(self, calendar_id: int) -> int:
        """Return how many organisations and groups chose the calendar."""
        ...

    async def get_holidays(
        self, calendar_ids: Collection[int], first_day: date, last_day: date
    ) -> list[Holiday]:
        """Return the holidays of the calendars between the two dates, by date."""
        ...

    async def add_holiday(self, holiday: Holiday) -> int:
        """Store a holiday and return its id; its calendar has no holiday on that date yet."""
        ...

    async def delete_holiday(self, calendar_id: int, holiday_id: int) -> bool:
        """Delete the calendar's holiday; ``False`` if the calendar has no such holiday."""
        ...

    async def get_organisation_holiday_calendars(self, organisation_id: int) -> frozenset[int]:
        """Return the ids of the calendars the organisation chose."""
        ...

    async def save_organisation_holiday_calendars(
        self, organisation_id: int, calendar_ids: frozenset[int]
    ) -> None:
        """Replace the organisation's calendar choice."""
        ...

    async def get_group_holidays(self, group_id: int) -> GroupHolidays:
        """Return the group's holiday choice (inherit, own calendars, days kept open)."""
        ...

    async def save_group_holidays(self, group_id: int, holidays: GroupHolidays) -> None:
        """Replace the group's holiday choice."""
        ...

    async def save_meeting(
        self, booking_id: int, meeting: MeetingRef, *, connection: int | None
    ) -> None:
        """Store the booking's meeting id, join link and the connection that made it.

        ``connection`` is the organisation's id, or ``None`` for the installation's (ADR 0131).
        """
        ...

    async def save_trial_call(
        self, booking_id: int, trial: TrialCall, *, connection: int | None
    ) -> None:
        """Store a new trial call (ADR 0071), its connection, and add one to the booking's count."""
        ...

    async def clear_trial_call(self, booking_id: int) -> None:
        """Forget the trial call's meeting and link; the count stays."""
        ...

    async def save_task(self, booking_id: int, task: ContactCenterTaskRef) -> None:
        """Store the booking's contact-center task: its id and the platform that holds it."""
        ...

    async def attach_task(self, booking_id: int, task: ContactCenterTaskRef) -> bool:
        """Store ``task`` on the booking only while it holds none; whether it was stored.

        The conditional write of a late task (ADR 0123 point 8), as a claim is conditional:
        a stale read never replaces a task the booking holds.
        """
        ...

    async def save_task_attempt(self, booking_id: int, task_kind: TaskKind | None) -> None:
        """Store the kind the latest create is about to be tried as (step 7a); ``None`` clears.

        Written before the platform answers, so that a task found afterwards without an answer
        (adoption) is given the kind of the latest attempt, not one read from the routing. It
        is cleared when a task is stored (``save_task``) and when an attempt fails for good.
        Never touches the kind of a stored task.
        """
        ...

    async def get_booking_by_meeting(self, meeting_id: str) -> Booking | None:
        """Return the booking whose meeting has ``meeting_id``."""
        ...

    async def get_booking_by_trial_meeting(self, meeting_id: str) -> Booking | None:
        """Return the booking whose open trial call (ADR 0071) is the meeting ``meeting_id``."""
        ...

    async def get_booking_by_task(self, task_id: str, kind: ContactCenterKind) -> Booking | None:
        """Return the booking whose contact-center task is ``task_id`` at platform ``kind``."""
        ...

    async def claim_booking(self, booking_id: int, claim: Claim) -> bool:
        """Record ``claim`` if the booking is confirmed and unclaimed (ADR 0043).

        Returns ``False`` when another agent claimed it first or it is no longer confirmed.
        Must run in a locked transaction.
        """
        ...

    async def release_claim(self, booking_id: int) -> None:
        """Clear the booking's claim, so it returns to the own queue (ADR 0043)."""
        ...

    async def claim_webhook_event(self, source: str, key: str, at: datetime) -> bool:
        """Remember that the event ``key`` from ``source`` was seen; ``False`` if it was before."""
        ...

    async def webhook_event_seen(self, source: str, key: str) -> bool:
        """Return whether the event ``key`` from ``source`` is remembered; remembers nothing."""
        ...

    async def forget_webhook_events(self, before: datetime) -> int:
        """Forget event keys seen before ``before``; return how many."""
        ...

    async def add_booking_event(self, event: BookingEvent) -> None:
        """Append an event to a booking's timeline."""
        ...

    async def get_booking_events(self, booking_id: int) -> list[BookingEvent]:
        """Return a booking's timeline, oldest first (access is checked by the caller)."""
        ...

    async def list_bookings(
        self, scope: Scope, group_id: int, lower: datetime, upper: datetime
    ) -> list[BookingOverview]:
        """Return the group's bookings with lower <= start < upper and their call status.

        The group must lie inside ``scope`` (ADR 0014); otherwise the list is empty.
        """
        ...

    async def get_call_status(self, booking_id: int) -> CallStatus | None:
        """Return the booking's aggregated call status, if anything happened yet."""
        ...

    async def save_call_status(self, status: CallStatus) -> None:
        """Create or replace the booking's aggregated call status."""
        ...

    async def get_direct_calls(self, group_id: int, since: datetime) -> list[DirectCall]:
        """Return the group's direct calls that started at or after ``since``, any status."""
        ...

    async def get_reminder_rules(self, group_id: int) -> list[ReminderRule]:
        """Return the group's reminder rules."""
        ...

    async def update_reminder_rule(
        self, group_id: int, channel: ChannelKind, minutes_before: int, rule: ReminderRule
    ) -> bool:
        """Replace the group's rule with this channel and offset (ADR 0084 step 5)."""
        ...

    async def add_reminder_rule(self, group_id: int, rule: ReminderRule) -> None:
        """Store a reminder rule; its channel and offset must be new for the group."""
        ...

    async def delete_reminder_rule(
        self, group_id: int, channel: ChannelKind, minutes_before: int
    ) -> bool:
        """Delete the group's rule; ``False`` if the group has no such rule."""
        ...

    async def get_channel_settings(self, organisation_id: int) -> list[ChannelSettings]:
        """Return the organisation's configured channels (never a secret value)."""
        ...

    async def save_channel_settings(
        self, organisation_id: int, config: ChannelConfig, secret: str | None, now: datetime
    ) -> None:
        """Create or replace the channel's settings.

        ``secret=None`` keeps the stored secret; a value replaces it, encrypted (ADR 0008).
        """
        ...

    async def delete_channel_settings(self, organisation_id: int, channel: ChannelKind) -> bool:
        """Remove the channel's settings and secret; ``False`` if none were stored."""
        ...

    async def get_group_texts(self, group_id: int) -> dict[tuple[str, str], str]:
        """Return the group's own message texts by ``(locale, block key)``."""
        ...

    async def save_group_text(self, group_id: int, locale: str, key: str, text: str | None) -> None:
        """Store the group's text of a block in a locale; ``None`` removes it."""
        ...

    async def get_organisation_texts(self, organisation_id: int) -> dict[tuple[str, str], str]:
        """Return the organisation's own texts by ``(locale, key)`` (ADR 0004)."""
        ...

    async def save_organisation_text(
        self, organisation_id: int, locale: str, key: str, text: str | None
    ) -> None:
        """Store the organisation's text of a key in a locale; ``None`` removes it."""
        ...

    async def get_all_organisation_texts(self) -> dict[tuple[int, str, str], str]:
        """Return every organisation's texts by ``(organisation id, locale, key)``."""
        ...

    async def get_global_texts(self) -> dict[tuple[str, str], str]:
        """Return the platform's own texts by ``(locale, key)`` (ADR 0004 §4)."""
        ...

    async def save_global_text(self, locale: str, key: str, text: str | None) -> None:
        """Store the platform's text of a key in a locale; ``None`` removes it."""
        ...

    async def get_languages(self) -> list[Language]:
        """Return the languages added in the portal, switched on or off (ADR 0004 §7)."""
        ...

    async def save_language(self, language: Language) -> None:
        """Store a language, new or changed."""
        ...

    async def delete_language(self, code: str) -> int:
        """Delete a language and the platform's texts in it; return how many texts went."""
        ...

    async def get_all_group_terms(self) -> dict[tuple[int, str, str], str]:
        """Return every group's own agent term words by ``(group id, locale, key)`` (ADR 0077)."""
        ...

    async def get_slot_usage(
        self, group_id: int, lower: datetime, upper: datetime
    ) -> list[SlotUsage]:
        """Return capacity and places taken of existing slots with lower <= start < upper.

        A place is taken by a booking that holds one (``HOLDS_PLACE``) and by an open proposal
        of a new time (ADR 0057 point 7).
        """
        ...

    async def get_slot(self, group_id: int, start: datetime) -> Slot | None:
        """Return the existing slot of the group at ``start``."""
        ...

    async def add_slot(self, slot: Slot) -> Slot:
        """Store a new slot and return it with its ID."""
        ...

    async def get_slot_by_id(self, slot_id: int) -> Slot | None:
        """Return the slot with ``slot_id``, legacy or pool, with its pool and occupied end.

        For the booking path only: the id comes from a stored booking, never from a request
        (ADR 0122: a booking that exists is placed by its own slot).
        """
        ...

    async def count_active_bookings(self, slot_id: int) -> int:
        """Return the places taken in the slot: bookings that hold one and open proposals."""
        ...

    async def upcoming_starts_for_email(
        self, group_id: int, email: str, after: datetime
    ) -> list[datetime]:
        """Return the starts of the group's scheduled bookings for ``email`` (ADR 0066).

        Only bookings that hold a place and end after ``after`` count. The address is
        compared without regard to (ASCII) case; only start times leave the adapter.
        """
        ...

    async def add_booking(self, booking: Booking) -> Booking:
        """Store a new booking and return it with its ID."""
        ...

    async def get_booking(self, booking_id: int, *, group_id: int | None = None) -> Booking | None:
        """Return the booking with ``booking_id``; with ``group_id`` only if it is that group's.

        The group filter is in SQL, so another group's id is answered as an unknown one and
        never reaches the second lock (ADR 0138 point 6).
        """
        ...

    async def record_usage(self, fact: UsageFact | StaffFact) -> bool:
        """Write one usage fact in a savepoint of this transaction (ADR 0117 point 1).

        Returns whether it was written. ``False`` when ``reporting_enabled`` is off, or when the
        insert failed: then the failure is logged without content and the transaction goes on, so
        reporting never fails a participant's action.
        """
        ...

    async def ended_slots(self, after: datetime, until: datetime, limit: int) -> EndedSlots:
        """Return the slots that ended in (``after``, ``until``], with their bookings (ADR 0117).

        At most about ``limit`` slots, oldest end first, and never half of the slots that end
        at the same moment: ``covered_until`` is ``until`` when everything fitted, otherwise
        the end of the last slot returned. No personal-data column is read.
        """
        ...

    async def slots_closed_until(self) -> datetime | None:
        """Return the end of the last slot whose closing facts were written, if any."""
        ...

    async def set_slots_closed_until(self, until: datetime) -> None:
        """Move the end of the last closed slot forwards, in the caller's transaction."""
        ...

    async def purge_personal_data(self, booking_id: int, now: datetime) -> None:
        """Set every PII column of the booking to NULL and record ``pii_purged_at``.

        Storage only: which jobs follow a purge (the rename of a minted guest, ADR 0123 point
        7) is the domain's rule, ``app.domain.purge.purge_booking``, which callers use.
        """
        ...

    async def mark_guest_minted(self, booking_id: int, at: datetime) -> None:
        """Remember that a guest was minted for the booking; keeps the first moment (ADR 0123)."""
        ...

    async def get_booking_by_public_ref(self, public_ref: str) -> Booking | None:
        """Return the booking named by ``public_ref`` (ADR 0093), or ``None``."""
        ...

    async def get_booking_by_token_hash(self, token_hash: str) -> Booking | None:
        """Return the booking whose management token hashes to ``token_hash``."""
        ...

    async def due_for_purge(self, candidates_before: datetime) -> list[DueBooking]:
        """Return the bookings of every group that may be overdue for a purge, with their ids.

        For the nightly sweep (system, no scope). Same selection as ``list_retention``.
        """
        ...

    async def find_rollable(
        self, purged_before: datetime, after_id: int, limit: int
    ) -> list[RollableBooking]:
        """Return up to ``limit`` booking rows purged before ``purged_before``, by id.

        Only rows with an id above ``after_id`` (keyset paging). The caller checks each row
        with ``booking_rollup.is_rollable``; the SQL only narrows the candidates (ADR 0102).
        """
        ...

    async def add_day_counts(self, counts: Sequence[DayCount]) -> None:
        """Add ``counts`` to the stored daily counts (per group, day and status)."""
        ...

    async def delete_booking_rows(self, booking_ids: Sequence[int]) -> None:
        """Delete the booking rows with their events, call status and finished jobs."""
        ...

    async def booking_totals(self, group_id: int) -> dict[BookingStatus, int]:
        """Return the group's bookings per status: live rows plus the merged daily counts."""
        ...

    async def list_retention(self, scope: Scope, candidates_before: datetime) -> RetentionFacts:
        """Return the retention counts per group in ``scope`` and the possibly overdue bookings.

        Counts, statuses and times only, never personal data or booking ids (ADR 0039).
        Candidates still hold personal data and ended or were cancelled before
        ``candidates_before``, or are suspended.
        """
        ...

    async def save_booking(self, booking: Booking) -> None:
        """Persist changes to an existing booking (status, cancelled_at)."""
        ...

    async def save_contact(self, booking_id: int, contact: Contact) -> None:
        """Replace the participant's details on a booking (ADR 0056 point 10)."""
        ...

    async def add_proposal(self, proposal: HeldProposal) -> HeldProposal:
        """Store a held proposal of a new time; it counts in its slot at once (ADR 0057)."""
        ...

    async def get_open_proposal(self, booking_id: int) -> HeldProposal | None:
        """Return the booking's open proposal, if any (ADR 0057).

        Open: not released, and the booking still awaits a new time; the same rule that makes a
        proposal take a place in ``get_slot_usage`` and ``count_active_bookings``.
        """
        ...

    async def find_open_proposals(
        self, group_id: int, lower: datetime, upper: datetime
    ) -> list[HeldProposal]:
        """Return the group's open proposals for a slot with lower <= start < upper (ADR 0057).

        Open as in ``get_open_proposal``; the agenda counts them like pending confirmations.
        """
        ...

    async def save_proposal(self, proposal: HeldProposal) -> None:
        """Persist a proposal's release (``released_at``, ``outcome``)."""
        ...

    async def find_bookings_by_phone(self, group_id: int, phone: str) -> list[Booking]:
        """Return the group's confirmed bookings with this phone number (E.164, ADR 0023)."""
        ...

    async def add_change_request(self, request: ChangeRequest) -> ChangeRequest:
        """Store a bot's change request and return it with its id (ADR 0023 step 2)."""
        ...

    async def get_change_request(self, public_id: str) -> ChangeRequest | None:
        """Return the change request with ``public_id``."""
        ...

    async def get_latest_change_request(self, booking_id: int) -> ChangeRequest | None:
        """Return the newest change request that matched the booking, open or not."""
        ...

    async def save_change_request(self, request: ChangeRequest) -> None:
        """Persist a request's confirmation, or its replacement by a newer one."""
        ...

    async def delete_change_requests_expired_before(self, cutoff: datetime) -> int:
        """Delete change requests that expired before ``cutoff``; return how many (step 2b)."""
        ...

    async def list_skills(
        self, scope: Scope, organisation_id: int, *, archived: bool = False
    ) -> list[Skill]:
        """Return the organisation's skills inside ``scope`` (ADR 0121); archived on request."""
        ...

    async def get_skill(self, scope: Scope, skill_id: int) -> Skill | None:
        """Return one skill, or ``None`` when it is missing or outside ``scope``."""
        ...

    async def save_skill(self, scope: Scope, skill: Skill) -> Skill:
        """Insert a skill (no id) or update its code and labels; ``slug_taken`` on a duplicate."""
        ...

    async def archive_skill(self, scope: Scope, skill_id: int, at: datetime) -> None:
        """Archive a skill; what already refers to it keeps it (ADR 0121 A28)."""
        ...

    async def skill_usage(self, scope: Scope, skill_id: int) -> SkillUsage:
        """Return how many staff, pools and not archived flows (current or draft) use the skill.

        ``staff`` counts the people who hold it and are a member of its organisation now, the same
        grants ``list_staff_skills`` returns.
        """
        ...

    async def list_staff_skills(self, scope: Scope, staff_id: int) -> frozenset[int]:
        """Return the skill ids a staff member holds in organisations they are a member of now.

        Someone without a membership in the organisation, a superuser included, therefore holds
        no skills there: a grant never outlives the membership for eligibility.
        """
        ...

    async def set_staff_skills(
        self,
        scope: Scope,
        staff_id: int,
        organisation_id: int,
        skill_ids: Collection[int],
        *,
        granted_by: int | None,
        at: datetime,
    ) -> tuple[frozenset[int], frozenset[int]]:
        """Replace a staff member's skills of one organisation; their other grants stay.

        Returns the skill ids granted and the skill ids taken away, so the change can be
        audited from what was really replaced (a grant left over from a membership that ended
        included).
        """
        ...

    async def list_capacity_pools(
        self, scope: Scope, organisation_id: int, *, archived: bool = False
    ) -> list[CapacityPool]:
        """Return the organisation's capacity pools inside ``scope``; archived on request."""
        ...

    async def get_capacity_pool(self, scope: Scope, pool_id: int) -> CapacityPool | None:
        """Return one pool, or ``None`` when it is missing or outside ``scope``."""
        ...

    async def save_capacity_pool(self, scope: Scope, pool: CapacityPool) -> CapacityPool:
        """Insert a pool (no id) or update its name and guaranteed skills; return it stored."""
        ...

    async def archive_capacity_pool(self, scope: Scope, pool_id: int, at: datetime) -> None:
        """Archive a pool; ``configuration_object_in_use`` while a flow not archived draws on it.

        A flow draws on it by its current or its draft revision.
        """
        ...

    async def get_pool_staffing(
        self, scope: Scope, pool_id: int, from_day: date | None = None
    ) -> PoolStaffing | None:
        """Return a counted pool's blocks and exceptions (from ``from_day`` on), each with its id.

        ``None`` for a pool that is missing, outside ``scope`` or legacy, and for a counted pool
        without a time zone (ADR 0122). Nothing reads it for a booking decision before step 5.
        """
        ...

    async def set_pool_timezone(self, scope: Scope, pool_id: int, timezone: str | None) -> bool:
        """Set a counted pool's time zone (``None`` clears it); ``False`` when no such pool.

        Raises:
            DomainError: ``invalid_configuration`` (field ``timezone``) for an unknown zone name.
        """
        ...

    async def get_pool_max_waiting(self, pool_id: int) -> int | None:
        """Return how many immediate requests may wait for a pool at once; ``None``: no limit.

        Not scoped: read inside an intake whose pool the flow named (ADR 0121 step 7).
        """
        ...

    async def set_pool_max_waiting(self, scope: Scope, pool_id: int, limit: int | None) -> bool:
        """Set a counted pool's waiting limit (``None`` clears it); ``False`` when no such pool.

        Raises:
            DomainError: ``invalid_configuration`` (field ``max_waiting``) outside 1 to 1000.
        """
        ...

    async def add_pool_rule(self, scope: Scope, pool_id: int, rule: ScheduleRule) -> int | None:
        """Store a weekly block of a counted pool; return its id, ``None`` when no such pool."""
        ...

    async def update_pool_rule(
        self, scope: Scope, pool_id: int, rule_id: int, rule: ScheduleRule
    ) -> bool:
        """Replace the pool's block ``rule_id``; ``False`` if the pool has no such block."""
        ...

    async def delete_pool_rule(self, scope: Scope, pool_id: int, rule_id: int) -> bool:
        """Delete the pool's block ``rule_id``; ``False`` if the pool has no such block."""
        ...

    async def add_pool_override(
        self, scope: Scope, pool_id: int, override: ScheduleOverride
    ) -> int | None:
        """Store an exception of a counted pool; return its id, ``None`` when no such pool."""
        ...

    async def update_pool_override(
        self, scope: Scope, pool_id: int, override_id: int, override: ScheduleOverride
    ) -> bool:
        """Replace the pool's exception ``override_id``; ``False`` if the pool has none such."""
        ...

    async def delete_pool_override(self, scope: Scope, pool_id: int, override_id: int) -> bool:
        """Delete the pool's exception ``override_id``; ``False`` if the pool has none such."""
        ...

    async def get_pool_slot(
        self, pool_id: int, group_id: int, start: datetime, occupied_until: datetime
    ) -> Slot | None:
        """Return the pool slot of one service, start and length (ADR 0122), or ``None``."""
        ...

    async def get_pool_commitments(
        self, pool_id: int, lower: datetime, upper: datetime
    ) -> list[Commitment]:
        """Return the pool's units held at any moment of ``lower`` to ``upper``.

        Not scoped: ``pool_id`` must come from a flow, never from request input.

        One per place taken in a pool slot: a booking that holds one and an open proposal of a
        new time. Derived from the bookings, never a second ledger (ADR 0122 point 4). After
        them, the units occupied by started work items that have not ended (ADR 0121 step 5),
        ``in_progress``, with their request's key, so a started appointment counts once
        (``one_per_key``); an occupation past its planned end is returned whatever ``lower``
        says, because an overrun lasts until it ends.
        """
        ...

    async def get_request_of_booking(self, booking_id: int) -> ServiceRequest | None:
        """Return the request of a booking (ADR 0121 step 5), or ``None`` when it has none.

        Not scoped: the booking id comes from a scoped lookup of the booking.
        """
        ...

    async def get_service_request(self, request_id: int) -> ServiceRequest | None:
        """Return a request by id; not scoped: for the worker's watchdog round only."""
        ...

    async def open_request_ids(self) -> list[int]:
        """Return the ids of every request the watchdog still watches, in id order.

        Queued, assigned and in progress: not terminal and not marked for recovery.
        """
        ...

    async def requests_in_recovery(self, group_id: int | None) -> list[ServiceRequest]:
        """Return the requests marked ``recovery_required``: of one service, or of every one.

        ADR 0121 step 5e: the supervisors' list and the recovery watch, in id order.
        """
        ...

    async def unclaimed_pool_bookings(self, ended_before: datetime) -> list[UnclaimedBooking]:
        """Return confirmed pool bookings with a flow, ended before the moment, without request.

        The watchdog makes an ``expired`` request for each one past its deadline (A33).
        """
        ...

    async def requests_holding_data(
        self, group_ids: Collection[int] | None = None
    ) -> list[ServiceRequest]:
        """Return every request without a booking that still holds personal data.

        Its request-level record, or an agent's pseudonym on one of its work items.
        ``group_ids`` limits it to those services (the retention overview of a scope); the
        worker's rounds read every service.
        """
        ...

    async def get_active_work_item(self, request_id: int) -> WorkItem | None:
        """Return the request's one active work item, or ``None``."""
        ...

    async def count_contact_moments_held_twice(self) -> int:
        """Count the bookings held twice (``contact_center_attempts.held_twice``).

        A booking that holds a task the platform has not reported over, while an active work
        item of its request is in the own queue (ADR 0123 point 8). A count only.
        """
        ...

    async def work_items_of(self, request_id: int) -> list[WorkItem]:
        """Return every work item of a request, oldest first (ADR 0121 step 6b)."""
        ...

    async def work_items_in_doubt(self) -> list[WorkItem]:
        """Return the contact-center attempts whose create's outcome is unknown, oldest first.

        ``dispatching`` and ``reconciliation_required``; not scoped: for the worker's fence
        round only (ADR 0121 step 6b).
        """
        ...

    async def add_service_request(
        self, request: ServiceRequest, data: RequestPersonalData | None = None
    ) -> ServiceRequest:
        """Store a new request and return it with its id.

        ``data`` is the request-level personal-data record of a request without a booking
        (decision D1): stored, and the request marked ``present``, only when it holds something.
        A request with a booking never takes one (its data stays on the booking).

        Raises:
            DomainError: ``invalid_configuration`` (field ``data``) for a record on a request
                with a booking.
        """
        ...

    async def add_work_item(self, item: WorkItem) -> WorkItem:
        """Store a new work item and return it with its id; one active per request."""
        ...

    async def update_service_request(self, request: ServiceRequest, seen: HandlingState) -> bool:
        """Write the request's handling, ``resolved_at``, ``watchdog_at`` and ``arrived_at``.

        Only if the stored handling is still ``seen``; returns ``False`` when another
        transaction changed it first (nothing written).
        """
        ...

    async def get_request_by_ref(self, public_ref: str) -> ServiceRequest | None:
        """Return the immediate request with this public reference, or ``None`` (ADR 0121 step 7).

        Not scoped: the participant's page authorises by its cookie, after this read.
        """
        ...

    async def get_request_by_intake_key(
        self, group_id: int, intake_key_hash: str
    ) -> ServiceRequest | None:
        """Return the service's immediate request made with this intake key, or ``None`` (A16)."""
        ...

    async def set_request_access(self, request_id: int, access_hash: str) -> bool:
        """Replace the hash of the participant's cookie value; ``False`` when it was emptied."""
        ...

    async def waiting_immediate(self, pool_id: int) -> list[ServiceRequest]:
        """Return the pool's immediate requests that wait or are claimed and not started.

        ``queued`` and ``assigned``, oldest first: the line that ``max_waiting`` bounds.
        """
        ...

    async def open_immediate(self, group_id: int) -> list[ServiceRequest]:
        """Return the service's immediate requests that are not finished, oldest first."""
        ...

    async def update_work_item(self, item: WorkItem, seen: WorkItemState) -> bool:
        """Write the work item's state, lease, start, occupation and end if its state is ``seen``.

        Setting ``ended_at`` releases its occupation; the condition makes that happen once.
        """
        ...

    async def get_request_personal_data(self, request_id: int) -> RequestPersonalData | None:
        """Return the request-level record of a request without a booking, or ``None``."""
        ...

    async def delete_request_personal_data(self, request_id: int, now: datetime) -> bool:
        """Delete the request-level record and mark the request ``deleted`` (decision D1).

        Also empties the pseudonyms on the request's work items, with or without a record, and
        the hashes that let a browser find the request again (ADR 0121 step 7). Returns
        ``False`` when there was nothing to remove: idempotent.
        """
        ...

    async def flows_on_pool(self, scope: Scope, pool_id: int) -> PoolFlows:
        """Return the not archived flows (current or draft) that draw on the pool.

        Only flows of groups inside ``scope`` are listed; ``hidden`` counts the others, so a
        group-scoped caller learns that more exist without learning which.
        """
        ...

    async def list_service_flows(self, scope: Scope, group_id: int) -> list[ServiceFlow]:
        """Return the group's flows inside ``scope``, each with its current and draft revision."""
        ...

    async def get_service_flow(self, scope: Scope, flow_id: int) -> ServiceFlow | None:
        """Return one flow, or ``None`` when it is missing or outside ``scope``."""
        ...

    async def save_draft(self, scope: Scope, flow: ServiceFlow) -> ServiceFlow:
        """Create a draft flow, or write the draft revision of an existing one (``flow.draft``)."""
        ...

    async def publish_draft(
        self, scope: Scope, flow_id: int, *, by: int | None, at: datetime
    ) -> ServiceFlow:
        """Make the flow's draft its current revision, stamped with who and when.

        ``by`` is ``None`` only for a development seed nobody stands behind (as the backfill).
        """
        ...

    async def discard_draft(self, scope: Scope, flow_id: int) -> None:
        """Delete the flow's unpublished draft; a flow never published is refused (delete it)."""
        ...

    async def delete_service_flow(self, scope: Scope, flow_id: int) -> None:
        """Delete a flow that was never active, with all its revisions and child rows.

        Refused (``check_flow_delete``) for a flow that is or was active and for one a booking
        refers to; a flow outside ``scope`` is missing.
        """
        ...

    async def set_flow_state(self, scope: Scope, flow_id: int, state: FlowState) -> ServiceFlow:
        """Activate (needs a current revision and a free default path), archive or reactivate."""
        ...

    async def flow_revision(self, flow_id: int, revision: int) -> FlowRevision | None:
        """Return one revision of a flow, published or not; no scope, for a resolved flow only."""
        ...

    async def ensure_default_flows(self, group_id: int) -> bool:
        """Create the legacy pool and default flows the group lacks; ``True`` when one was made.

        The rule is ``app.domain.default_flows`` (ADR 0121 step 2e): additive and idempotent, it
        never changes or deletes an existing pool or flow. The writers of a group and of its
        weekly rules call it in their own transaction; it is the only way a legacy revision is
        written. A group that does not exist gives ``False``. Needs a write transaction.
        """
        ...

    async def groups_missing_default_flows(self) -> list[int]:
        """Return the ids of the groups that ``ensure_default_flows`` would give a row, by id.

        Archived groups are included. Reads only, so a read transaction is enough (ADR 0121
        step 2e).
        """
        ...

    async def replace_jobs(self, booking_id: int, jobs: Sequence[PlannedJob]) -> None:
        """Delete the booking's pending jobs and store ``jobs`` instead (CLAUDE.md)."""
        ...

    async def add_jobs(self, booking_id: int, jobs: Sequence[PlannedJob]) -> None:
        """Store ``jobs`` next to the booking's pending jobs."""
        ...

    async def delete_pending_jobs(self, booking_id: int, types: Collection[JobType]) -> None:
        """Delete the booking's pending jobs of the given types."""
        ...

    async def claim_booking_job(self, booking_id: int, job_type: JobType, now: datetime) -> bool:
        """Take the booking's pending job of ``job_type`` for the caller, as the worker would.

        Returns whether it was taken; ``False`` when the job is gone, done, or already claimed
        (by the worker), so only one side makes the external resource.
        """
        ...

    async def finish_booking_job(self, booking_id: int, job_type: JobType, *, done: bool) -> None:
        """Settle a job taken with ``claim_booking_job``: done, or back to pending for a retry."""
        ...

    async def active_jobs(self, limit: int) -> ActiveJobs:
        """Return the first ``limit`` running or failed jobs and how many there are in all.

        Running first, newest first; never a payload or a booking (ADR 0061 §2).
        """
        ...

    async def get_booking_jobs(self, booking_id: int) -> list[JobSummary]:
        """Return the booking's jobs, oldest first, for its page (ADR 0068)."""
        ...

    async def count_group_jobs(self, group_id: int, overdue_before: datetime) -> JobCounts:
        """Count the group's failed jobs and its pending jobs planned before ``overdue_before``."""
        ...

    async def count_jobs(self, overdue_before: datetime) -> QueueCounts:
        """Count the jobs of the whole installation by status (ADR 0159)."""
        ...

    async def all_alert_targets(self) -> list[AlertTarget]:
        """Return every alert target, of the platform and of every organisation (ADR 0082)."""
        ...

    async def alert_targets_of(self, organisation_id: int | None) -> list[AlertTarget]:
        """Return the alert targets of one organisation, or of the platform (``None``)."""
        ...

    async def add_alert_target(self, target: AlertTarget) -> int:
        """Store a new alert target and return its id."""
        ...

    async def alert_target_by_question(self, question_hash: str) -> AlertTarget | None:
        """Return the target whose open question hashes to ``question_hash`` (ADR 0162)."""
        ...

    async def save_alert_question(self, target: AlertTarget) -> None:
        """Store when a target was asked and answered, and its open question (ADR 0162)."""
        ...

    async def delete_alert_target(self, target_id: int) -> None:
        """Remove an alert target and what was sent to it."""
        ...

    async def add_held_change(self, change: HeldChange) -> int:
        """Store a heavy change that waits, its request sealed; return its id (ADR 0162)."""
        ...

    async def held_changes(self) -> list[HeldChange]:
        """Return every held change that is kept, the newest first."""
        ...

    async def count_open_held_changes(self) -> int:
        """Return how many held changes can still happen, without opening one."""
        ...

    async def held_change(self, change_id: int) -> HeldChange | None:
        """Return one held change."""
        ...

    async def held_change_by_token(self, token_hash: str) -> HeldChange | None:
        """Return the held change whose stop link hashes to ``token_hash``."""
        ...

    async def save_held_change(self, change: HeldChange) -> None:
        """Store where a held change is; what a closed one held is deleted."""
        ...

    async def delete_held_change(self, change_id: int) -> None:
        """Remove a held change."""
        ...

    async def alert_delivery_states(self) -> list[DeliveryState]:
        """Return what was sent of each alert to each target."""
        ...

    async def save_alert_delivery(self, state: DeliveryState) -> None:
        """Store what was sent of one alert to one target."""
        ...

    async def request_samples(self, since: datetime) -> list[RequestSample]:
        """Return the ``integration.request`` events at or after ``since`` that name a platform.

        ADR 0082 point 7: the health state is computed from these (outcome, organisation,
        platform, time); events written before the platform was recorded are left out.
        """
        ...

    async def token_refresh_failed_since(self, since: datetime) -> bool:
        """Return whether a Webex token refresh failed at or after ``since``.

        The security event ``webex.token_refresh``; the Service App is shared, so it counts for
        every organisation.
        """
        ...

    async def failed_probe_organisations(self, since: datetime) -> frozenset[str]:
        """Return the organisations whose group check failed on its probe work item since ``since``.

        An ``integration.check`` failure with a ``wxcc.probe.*`` reason (ADR 0082 point 2).
        """
        ...

    async def get_health(self) -> tuple[HealthEntry, ...]:
        """Return the health of every connection as last evaluated (ADR 0082 point 7)."""
        ...

    async def save_health(self, entries: Sequence[HealthEntry], at: datetime) -> None:
        """Replace the stored health of every connection."""
        ...

    async def save_inbound_event(self, event: InboundEvent) -> None:
        """Store ``event`` as its platform's latest verified webhook (ADR 0082 point 5)."""
        ...

    async def get_inbound_events(self) -> tuple[InboundEvent, ...]:
        """Return each platform's latest verified webhook, if any came in."""
        ...

    async def stale_tasks(self, unchanged_before: datetime, limit: int) -> list[StaleTask]:
        """Return up to ``limit`` bookings whose task a webhook should have moved by now.

        Their call status is ``queued`` or ``connected``, the booking started before
        ``unchanged_before`` and its status has not changed since then; the booking still has
        its task id (not purged). The longest unchanged come first (ADR 0082 point 6).
        """
        ...

    async def save_worker_heartbeat(self, heartbeat: WorkerHeartbeat) -> None:
        """Store the worker's heartbeat row, replacing the previous one (ADR 0068)."""
        ...

    async def get_worker_heartbeat(self) -> WorkerHeartbeat | None:
        """Return the worker's latest heartbeat row, if it ever wrote one."""
        ...

    async def get_shortfall_acceptances(
        self, group_id: int, lower: datetime, upper: datetime
    ) -> list[ShortfallAcceptance]:
        """Return the group's accepted shortfalls of slots starting in [lower, upper)."""
        ...

    async def save_shortfall_acceptance(self, acceptance: ShortfallAcceptance) -> None:
        """Store a planner's acceptance; it replaces an earlier one for the same slot."""
        ...

    async def get_shortfall_watches(self, group_id: int) -> list[ShortfallWatch]:
        """Return the group's shortfall watches (ADR 0057 point 6), earliest slot first."""
        ...

    async def save_shortfall_watches(self, watches: Sequence[ShortfallWatch]) -> None:
        """Store the watches; one for a slot already watched replaces it."""
        ...

    async def delete_shortfall_watches(self, group_id: int, starts: Sequence[datetime]) -> None:
        """Forget the group's watches of the slots starting at ``starts``."""
        ...

    async def count_audit_events(
        self,
        action: str,
        since: datetime,
        *,
        actor: str | None = None,
        outcome: Outcome | None = None,
    ) -> int:
        """Return how many events with ``action`` happened since then.

        ``actor`` and ``outcome`` narrow the count when given. The count is installation-wide
        and takes no scope: the caller has checked the permission that allows it (a count of one
        person's successes for ``app.domain.activity_alert``, the shadow mismatches of ADR 0049
        for System status).
        """
        ...

    async def get_closures(self, group_id: int, now: datetime) -> list[Closure]:
        """Return the group's closures that have not ended at ``now``, earliest first."""
        ...

    async def get_closure(self, closure_id: int) -> Closure | None:
        """Return the closure with ``closure_id``."""
        ...

    async def add_closure(self, closure: Closure) -> Closure:
        """Store a new closure with its notices and return it with its id."""
        ...

    async def save_closure(self, closure: Closure) -> None:
        """Store the end and the notices of an existing closure."""
        ...

    async def get_closure_image(self, closure_id: int) -> ImageFile | None:
        """Return the stored image of the closure, if it has one."""
        ...

    async def save_closure_image(
        self, closure_id: int, text: ImageText, image: ImageFile | None
    ) -> None:
        """Store the closure's image with ``text``; ``image`` ``None`` keeps the stored file.

        Replacing a file deletes the old one: a closure has one image at most.
        """
        ...

    async def remove_closure_image(self, closure_id: int) -> None:
        """Delete the closure's image, if it has one."""
        ...

    async def list_scenarios(
        self, scope: Scope, organisation_id: int, group_id: int | None
    ) -> list[ClosureScenario]:
        """Return the scenarios of a group, or with ``group_id`` ``None`` of the organisation.

        Sorted by name, inside ``scope``: a group scenario when its group is in scope, an
        organisation scenario when its organisation or any of its groups is. The organisation
        is always given, so a group id never reaches another organisation's scenarios.
        """
        ...

    async def get_scenario(self, scenario_id: int) -> ClosureScenario | None:
        """Return the scenario with ``scenario_id`` (the caller checks whose it is)."""
        ...

    async def add_scenario(self, scenario: ClosureScenario) -> ClosureScenario:
        """Store a new scenario and return it with its id."""
        ...

    async def save_scenario(self, scenario: ClosureScenario) -> None:
        """Store the name, texts and contact block of a scenario; its image has its own calls."""
        ...

    async def delete_scenario(self, scenario_id: int) -> None:
        """Delete the scenario and its image."""
        ...

    async def get_scenario_image(self, scenario_id: int) -> ImageFile | None:
        """Return the stored image of the scenario, if it has one."""
        ...

    async def save_scenario_image(
        self, scenario_id: int, text: ImageText, image: ImageFile | None
    ) -> None:
        """Store the scenario's image with ``text``; ``image`` ``None`` keeps the stored file."""
        ...

    async def remove_scenario_image(self, scenario_id: int) -> None:
        """Delete the scenario's image, if it has one."""
        ...

    async def find_confirmed_bookings(
        self, group_id: int, lower: datetime, upper: datetime | None, *, include_pool: bool = False
    ) -> list[Booking]:
        """Return the group's confirmed scheduled bookings with lower <= start < upper.

        ``upper=None`` means no upper bound. For the domain's own use, not for listings.
        By default only bookings on the service's own (legacy) slots, as the agenda and
        shortfall callers need; ``include_pool=True`` adds bookings on pool slots (ADR 0122),
        for the callers that act on a booking whatever supplies its place: an emergency closure
        suspends them all (ADR 0024, decision P4).
        """
        ...

    async def count_confirmed_bookings(
        self, windows: Mapping[int, tuple[datetime, datetime]]
    ) -> dict[int, int]:
        """Return per group id the confirmed scheduled bookings with lower <= start < upper.

        ``windows`` maps each group id to its own ``(lower, upper)``. Counts only, for the
        overview's day totals (ADR 0061): bookings on the service's own slots and on a pool
        (ADR 0122). Every group in ``windows`` is in the result, 0 when it has none, and no
        other group is; the adapter counts in the database and loads no bookings.
        """
        ...

    async def count_new_bookings(self, edges: Sequence[datetime]) -> dict[int, list[int]]:
        """Return per group id how many bookings were made in each period (ADR 0160).

        ``edges`` are the moments between the periods, oldest first: period ``i`` runs from
        ``edges[i]`` up to ``edges[i + 1]``. Counted by the moment a booking was made: every
        appointment that held a place, whatever became of it; not a move, not a refused booking
        and not a direct call. A group without any is left out.
        """
        ...

    async def get_agenda_records(
        self, spans: Mapping[int, AgendaRange], now: datetime
    ) -> dict[int, AgendaRecords]:
        """Return per group id the records its agenda over its span needs (ADR 0044).

        ``spans`` maps each group id to its own range. The same records as reading each group
        with ``get_schedule``, ``get_group_holidays``, ``get_organisation_holiday_calendars``,
        ``find_agenda_bookings``, ``find_open_proposals``, ``get_closures`` and
        ``get_shortfall_acceptances``, the bookings as counts per start; but in a number of
        queries that does not grow with the number of groups. A group that does not exist is
        left out.
        """
        ...

    async def find_agenda_bookings(
        self, group_id: int, lower: datetime, upper: datetime
    ) -> list[Booking]:
        """Return the group's scheduled bookings in the agenda (``IN_AGENDA``) in [lower, upper).

        Confirmed ones and those awaiting the participant's confirmation (ADR 0056 point 11).
        """
        ...

    async def list_suspended_bookings(
        self, scope: Scope, group_id: int, status: BookingStatus = BookingStatus.SUSPENDED
    ) -> list[Booking]:
        """Return the group's bookings on hold with ``status``, earliest first.

        ``status`` is ``suspended`` (a closure, ADR 0024) or ``awaiting_rebook`` (a planner's
        request, ADR 0044). The group must lie inside ``scope`` (ADR 0014); otherwise the list
        is empty.
        """
        ...

    async def list_new_bookings(
        self, scope: Scope, group_id: int, since: datetime, now: datetime
    ) -> list[NewBooking]:
        """Return the group's bookings made from ``since`` up to ``now``, newest first (ADR 0160).

        Only appointments that still hold a place (``IN_AGENDA``) and start after ``now``, on
        any slot. A booking that was moved counts from the moment the first one was made. The
        group must lie inside ``scope`` (ADR 0014); otherwise the list is empty.
        """
        ...

    async def latest_suspended_end(self, closure_id: int) -> datetime | None:
        """Return the latest slot end of the bookings still on hold in a closure, if any.

        Times only: the closure page derives the date the data is deleted by (ADR 0102).
        """
        ...

    async def get_api_settings(self) -> ApiSettings:
        """Return the machine API's switches (both off when never saved, ADR 0023)."""
        ...

    async def save_api_settings(self, settings: ApiSettings) -> None:
        """Store the machine API's switches."""
        ...

    async def list_api_clients(self, scope: Scope) -> list[ApiClient]:
        """Return the API clients of the organisations inside ``scope``, ordered by name."""
        ...

    async def get_api_client(self, client_id: str) -> ApiClient | None:
        """Return the API client with the public ``client_id``."""
        ...

    async def add_api_client(self, client: ApiClient) -> ApiClient:
        """Store a new API client and return it with its id."""
        ...

    async def save_api_client(self, client: ApiClient) -> None:
        """Store the changed fields of an existing API client (its organisation never changes)."""
        ...

    async def delete_api_client(self, client_id: str) -> None:
        """Erase the client's row; its access tokens and group grants go with it."""
        ...

    async def add_access_token(self, token: AccessToken) -> None:
        """Store an issued access token (its hash only)."""
        ...

    async def get_access_token(self, token_hash: str) -> AccessToken | None:
        """Return the stored access token with ``token_hash``."""
        ...

    async def revoke_access_tokens(self, client_id: str) -> int:
        """Delete every access token of the client; return how many were live."""
        ...

    async def prune_access_tokens(self, client_id: str, now: datetime, keep: int) -> None:
        """Delete expired tokens of every client, and all but the newest ``keep`` of this one."""
        ...

    async def get_release_check(self) -> ReleaseCheck | None:
        """Return the outcome of the latest release check (ADR 0029), if there was one."""
        ...

    async def save_release_check(self, check: ReleaseCheck) -> None:
        """Replace the outcome of the latest release check."""
        ...

    async def get_release_listing(self) -> list[ListedRelease]:
        """Return the listing the last successful check stored (ADR 0067), newest first."""
        ...

    async def save_release_listing(self, listing: Sequence[ListedRelease]) -> None:
        """Replace the stored listing."""
        ...

    async def get_running_versions(self, limit: int = 2) -> list[RunningVersion]:
        """Return the versions this installation ran, newest first (ADR 0067)."""
        ...

    async def add_running_version(self, running: RunningVersion) -> RunningVersion:
        """Record a version seen at start-up."""
        ...

    async def data_migration_progress(self) -> list[DataMigrationProgress]:
        """Return the progress of every long data migration, by name (ADR 0116 point 8)."""
        ...

    async def save_data_migration(self, progress: DataMigrationProgress) -> None:
        """Write the row of ``progress.name``, which the expand migration registered.

        A row that is not there is not created: the guard of a contract migration relies on it.
        """
        ...

    async def list_identity_providers(self, scope: Scope) -> list[OrganisationProvider]:
        """Return the organisation providers of the organisations inside ``scope`` (ADR 0083).

        Providers belong to an organisation, so only the organisation part of the scope (or
        ``everything``) matches them. Ordered by organisation and key.
        """
        ...

    async def get_identity_provider(self, key: str) -> OrganisationProvider | None:
        """Return the provider with ``key`` (unique on the installation)."""
        ...

    async def add_identity_provider(
        self, provider: OrganisationProvider, secret: str | None
    ) -> OrganisationProvider:
        """Store a new provider and return it with its id.

        ``secret`` is sealed by the adapter (ADR 0008) and never read back into the domain.

        Raises:
            LookupError: The organisation does not exist.
        """
        ...

    async def save_identity_provider(
        self, provider: OrganisationProvider, secret: str | None
    ) -> None:
        """Store the changes of an existing provider; ``secret=None`` keeps the stored one."""
        ...

    async def delete_identity_provider(self, key: str) -> bool:
        """Remove the provider, its secret and its keys; ``False`` if there was none."""
        ...

    async def list_login_domains(
        self, scope: Scope, provider: str | None = None
    ) -> list[DomainClaim]:
        """Return the e-mail domains claimed by providers inside ``scope``, by domain (ADR 0083).

        Like the providers, only the organisation part of the scope (or ``everything``)
        matches; ``provider`` narrows to one provider.
        """
        ...

    async def add_login_domain(self, claim: DomainClaim) -> DomainClaim:
        """Store a new domain claim and return it with its id.

        Raises:
            LookupError: The provider does not exist.
        """
        ...

    async def save_login_domain(self, claim: DomainClaim) -> None:
        """Store the state and times of an existing domain claim."""
        ...

    async def delete_login_domain(self, claim_id: int) -> bool:
        """Remove one domain claim; ``False`` if there was none."""
        ...

    async def retired_login_suffixes(self) -> list[RetiredSuffix]:
        """Return the platform suffixes that were replaced and may still be carried (ADR 0106)."""
        ...

    async def retire_login_suffix(self, suffix: str, since: datetime) -> None:
        """Remember a replaced platform suffix; one already remembered keeps its first date."""
        ...

    async def forget_login_suffix(self, suffix: str) -> bool:
        """Stop remembering a retired suffix; ``False`` if it was not remembered."""
        ...

    async def get_signing_keys(self, provider_key: str) -> list[SigningKey]:
        """Return the provider's key pairs (public side), newest first."""
        ...

    async def add_signing_key(self, provider_key: str, key: GeneratedKey, now: datetime) -> None:
        """Store a generated key pair; the private part is sealed by the adapter."""
        ...

    async def retire_signing_keys(self, provider_key: str, *, keep: str, at: datetime) -> None:
        """Mark every current key of the provider except ``keep`` as retired at ``at``."""
        ...

    async def published_signing_keys(self, now: datetime) -> list[SigningKey]:
        """Return the keys of every provider that belong in the JWKS at ``now``."""
        ...

    async def get_update_requests(self, limit: int = 20) -> list[UpdateRequest]:
        """Return the newest update requests, newest first.

        Updates concern the installation, not an organisation or group (``system.update`` is
        a global permission), so there is no scope.
        """
        ...

    async def add_update_request(self, request: UpdateRequest) -> UpdateRequest:
        """Store a new request and return it with its id."""
        ...

    async def save_update_request(self, request: UpdateRequest) -> None:
        """Store the status, times and reason of an existing request."""
        ...

    async def get_events(self, actions: Sequence[str], limit: int) -> list[AuditEntry]:
        """Return the newest audit events with one of ``actions``, with the actors' names.

        Only for events every admin may see, such as role changes (ADR 0039 item 7).
        """
        ...

    async def get_custom_roles(self) -> list[CustomRole]:
        """Return every custom role, ordered by id (ADR 0039)."""
        ...

    async def get_custom_role(self, role_id: int) -> CustomRole | None:
        """Return the custom role with ``role_id``."""
        ...

    async def add_custom_role(self, role: CustomRole) -> CustomRole:
        """Store a new custom role (its id is ignored) and return it with its id."""
        ...

    async def save_custom_role(self, role: CustomRole) -> None:
        """Store names, claim value, permissions and version of an existing custom role."""
        ...

    async def delete_custom_role(self, role_id: int) -> None:
        """Delete a custom role."""

    async def get_maintenance_state(self) -> MaintenanceState:
        """Return the maintenance switch of the installation (ADR 0038); off if never set."""
        ...

    async def save_maintenance_state(self, state: MaintenanceState) -> None:
        """Replace the maintenance switch."""
        ...

    async def get_certificate_check(self) -> CertificateCheck | None:
        """Return the latest check of the public address's certificate (ADR 0064), if any."""
        ...

    async def save_certificate_check(self, check: CertificateCheck) -> None:
        """Replace the latest certificate check."""
        ...

    async def ensure_instance_id(self) -> str:
        """Return the installation's id, making and storing it on first use (ADR 0086)."""
        ...

    async def get_instance_id(self) -> str | None:
        """Return the installation's id, or ``None`` before the first start made one."""
        ...

    async def store_probe_nonce(self, digest: str, at: datetime) -> None:
        """Keep the hash of the one pending probe nonce, replacing any earlier one."""
        ...

    async def take_probe_nonce(self, digest: str, not_before: datetime) -> bool:
        """Consume the pending nonce when it matches ``digest`` and is newer than ``not_before``."""
        ...

    async def get_address_checks(self) -> list[AddressCheck]:
        """Return the latest round trip per address (ADR 0086)."""
        ...

    async def save_address_check(self, check: AddressCheck) -> None:
        """Replace the latest round trip of ``check.kind``."""
        ...

    async def add_call_message(self, message: CallMessage) -> bool:
        """Store a message of a booking's chat; ``False`` when its provider id is stored already.

        Locked transactions only (ADR 0123 step 7b); the text is personal data.
        """
        ...

    async def messages_of_call(
        self, booking_id: int, since: int = 0, limit: int | None = None
    ) -> list[CallMessage]:
        """Return a booking's chat in arrival order (by id), only what is newer than ``since``.

        The caller checks the participant's session; ``limit`` cuts the answer (``None``: all).
        """
        ...

    async def call_message_by_provider_id(
        self, booking_id: int, provider_message_id: str
    ) -> CallMessage | None:
        """Return the booking's message with that provider id, or ``None``."""
        ...

    async def participant_message_times(self, booking_id: int, after: datetime) -> list[datetime]:
        """Return the times of the participant's messages later than ``after`` (the rate window)."""
        ...

    async def call_message_states(self, booking_id: int, ids: list[int]) -> dict[int, ChatState]:
        """Return the state of the participant's messages among ``ids``."""
        ...

    async def has_refused_call_message(self, booking_id: int) -> bool:
        """Return whether the platform refused a message of the booking's chat."""
        ...

    async def confirm_call_message(self, booking_id: int, provider_message_id: str) -> bool:
        """Mark the booking's ``sent`` message ``delivered``; ``False`` when there is none."""
        ...

    async def refuse_sent_call_messages(self, booking_id: int) -> int:
        """Mark every ``sent`` message of the booking ``refused``; return how many."""
        ...

    async def count_call_messages(self, booking_id: int) -> int:
        """Return how many messages a booking's chat holds (the bound of the chat, step 7b)."""
        ...

    async def sent_call_message_ids(self, booking_id: int) -> list[str]:
        """Return the provider ids of the booking's messages that wait for their confirmation."""
        ...

    async def withdraw_call_message(self, booking_id: int, provider_message_id: str) -> bool:
        """Delete one ``sent`` message that never reached the platform; ``False`` if none.

        The call page's sending (ADR 0123 step 7c) stores a message before it hands it to the
        platform and takes it back when the platform could not be reached.
        """
        ...

    async def delete_call_messages(self, booking_id: int) -> None:
        """Delete a booking's chat (its purge, ADR 0123 step 7b)."""
        ...

    async def provisioning_prefix(self, organisation_id: int) -> str | None:
        """Return the prefix the organisation's contact-center objects carry; ``None``: not set.

        The organisation id comes from ``authorize_organisation``, never from request input.
        """
        ...

    async def provisioning_prefixes(self) -> dict[int, str]:
        """Return every organisation's stored prefix by organisation id (the overlap check)."""
        ...

    async def save_provisioning_prefix(
        self, organisation_id: int, prefix: str, now: datetime
    ) -> None:
        """Store the organisation's prefix (ADR 0132 point 2); locked transactions only."""
        ...

    async def provisioned_objects(self, organisation_id: int) -> list[ProvisionedObject]:
        """Return what OpenPlanner made in the organisation's contact center, oldest first."""
        ...

    async def add_provisioned_object(self, organisation_id: int, item: ProvisionedObject) -> None:
        """Record an object OpenPlanner made (ADR 0132 point 2); locked transactions only."""
        ...

    async def drop_provisioned_object(
        self, organisation_id: int, kind: ObjectKind, platform_id: str
    ) -> None:
        """Drop the record of an object *Remove* deleted (ADR 0132 step 4); locked only."""
        ...

    async def get_secret_sighting(self, platform: str) -> Sighting | None:
        """Return when the installation's webhook secret of ``platform`` was first seen.

        A keyed fingerprint and a time, never the secret (ADR 0124 point 8); ``None`` before.
        """
        ...

    async def save_secret_sighting(self, platform: str, sighting: Sighting) -> None:
        """Store the first sighting of the installation's webhook secret of ``platform``."""
        ...

    async def delete_address_check(self, kind: AddressKind) -> None:
        """Forget the stored round trip of ``kind`` (the address was unset)."""
        ...

    async def get_mail_domain_checks(self) -> list[MailDomainCheck]:
        """Return the latest verdicts per sender domain and DKIM selector (ADR 0073 step 2)."""
        ...

    async def save_mail_domain_check(self, check: MailDomainCheck) -> None:
        """Replace the stored verdicts of ``check.domain`` with ``check.selector``."""
        ...

    async def delete_mail_domain_check(self, domain: str, selector: str) -> None:
        """Forget the stored verdicts of a sender that is no longer in use."""
        ...

    async def add_load_cells(self, cells: Sequence[LoadCell]) -> None:
        """Add the write-transaction counts of an hour and process to its stored row (ADR 0036)."""
        ...

    async def load_cells_since(self, since: datetime) -> list[LoadCell]:
        """Return the stored hourly counts from ``since`` on, oldest first (ADR 0036)."""
        ...

    async def prune_load_cells(self, before: datetime) -> int:
        """Delete the hourly counts before ``before`` and return how many rows went."""
        ...

    async def get_own_certificate(self) -> OwnCertificate | None:
        """Return the uploaded own certificate (ADR 0070); ``None`` without one."""
        ...

    async def save_own_certificate(self, certificate: OwnCertificate) -> None:
        """Store or replace the own certificate's chain and public data (never a key)."""
        ...

    async def delete_own_certificate(self) -> bool:
        """Remove the own certificate; return whether there was one."""
        ...

    async def settings_version(self) -> int:
        """Return the counter that goes up with every settings change (ADR 0042); 0 if never."""
        ...

    async def platform_settings(self) -> dict[str, object]:
        """Return the stored portal values of class C settings by key, as plain JSON values."""
        ...

    async def platform_setting_expiries(self) -> dict[str, datetime]:
        """Return when stored values lapse, for the keys that have an expiry (``LOG_LEVEL``)."""
        ...

    async def save_platform_setting(
        self, key: str, value: object, updated_at: datetime, expires_at: datetime | None
    ) -> None:
        """Store or replace the portal value of ``key`` (a plain JSON value)."""
        ...

    async def delete_platform_setting(self, key: str) -> bool:
        """Remove the portal value of ``key``; return whether there was one."""
        ...

    async def bump_settings_version(self) -> int:
        """Raise ``settings_version`` by one and return the new value (ADR 0042 §6)."""
        ...

    async def read_configuration(
        self, now: datetime, locked_settings: frozenset[str], *, secrets: bool = True
    ) -> ConfigurationSnapshot:
        """Return the configuration as a tree of the document's shape, with its usage facts.

        With ``secrets`` false no sealed value is opened, so an export without secrets cannot
        fail on a value that cannot be opened here (a rotated key, a damaged row).
        """
        ...

    async def apply_configuration(self, changes: Sequence[Change]) -> int:
        """Write the changes of a plan in order and return the new settings version (ADR 0099)."""
        ...

    async def platform_secrets(self) -> dict[str, str]:
        """Return the class C secrets set in the portal, opened (empty without a settings key)."""
        ...

    async def secrets_available(self) -> bool:
        """Return whether secrets can be sealed here (``SETTINGS_ENCRYPTION_KEY`` is set)."""
        ...

    async def save_platform_secret(self, key: str, value: str, updated_at: datetime) -> None:
        """Seal and store the portal value of the secret ``key`` (ADR 0008)."""
        ...

    async def delete_platform_secret(self, key: str) -> bool:
        """Remove the sealed portal value of ``key``; return whether there was one."""
        ...

    async def organisation_settings(self) -> dict[int, dict[str, object]]:
        """Return every organisation's stored class D values by organisation id (step 5)."""
        ...

    async def save_organisation_setting(
        self, organisation_id: int, key: str, value: object, updated_at: datetime
    ) -> None:
        """Store or replace one organisation's value of ``key`` (a plain JSON value)."""
        ...

    async def delete_organisation_setting(self, organisation_id: int, key: str) -> bool:
        """Remove one organisation's value of ``key``; return whether there was one."""
        ...

    async def list_log_destinations(self, scope: Scope) -> list[LogDestination]:
        """Return the log destinations inside ``scope``, ordered by name (ADR 0085).

        They belong to the installation, so only a scope that matches everything sees them.
        """
        ...

    async def get_log_destination(self, destination_id: int) -> LogDestination | None:
        """Return the destination with ``destination_id``."""
        ...

    async def add_log_destination(
        self, destination: LogDestination, secret: str | None
    ) -> LogDestination:
        """Store a new destination and return it with its id.

        ``secret`` is sealed by the adapter (ADR 0008) and never read back into the domain.

        Raises:
            DomainError: ``log_destination_name_taken``.
        """
        ...

    async def save_log_destination(self, destination: LogDestination, secret: str | None) -> None:
        """Store the changes of a destination; ``secret=None`` keeps the stored credential.

        Raises:
            DomainError: ``log_destination_not_found`` or ``log_destination_name_taken``.
        """
        ...

    async def delete_log_destination(self, destination_id: int) -> bool:
        """Remove the destination, its credential and its status; ``False`` if there was none."""
        ...

    async def save_log_destination_status(self, status: DestinationStatus, at: datetime) -> None:
        """Store what one process reports about a destination (counters and a reason)."""
        ...

    async def list_log_destination_status(self, scope: Scope) -> list[DestinationStatus]:
        """Return the status every process reported, for a scope that matches everything."""
        ...


class UsageStore(Protocol):
    """What the rollup, the backfill and the usage reports read and write (ADR 0117).

    Kept apart from ``Transaction``, which only gained ``record_usage``: the web path writes
    facts, and only the worker's rollup, retention and backfill, the System status card and the
    reports (filtered by the reader's ``Scope``, ADR 0117 point 11) use these.
    """

    async def record_usage(self, fact: UsageFact | StaffFact) -> bool:
        """Write one usage fact in a savepoint (the same method as ``Transaction``'s)."""
        ...

    async def list_report_groups(self, scope: Scope) -> list[ReportGroup]:
        """Return the groups inside ``scope``, archived ones too, by organisation and name."""
        ...

    async def read_usage_cells(
        self,
        scope: Scope,
        group_ids: Sequence[int],
        first_hour: datetime,
        last_hour: datetime,
        metric: str | None = None,
    ) -> list[UsageCell]:
        """Return the hourly cells of ``group_ids`` in ``scope`` in the half-open hour range.

        ``metric`` limits them to one metric (a screen that reads one need not load the rest).
        """
        ...

    async def read_day_status_counts(
        self, scope: Scope, group_ids: Sequence[int], first_day: date, last_day: date
    ) -> list[DayStatusCount]:
        """Return the day counts from before reporting of ``group_ids`` in ``scope``."""
        ...

    async def read_pool_report_inputs(
        self, scope: Scope, organisation_slug: str, first_day: date, last_day: date
    ) -> PoolInputs | None:
        """Return the counted pools of the organisation inside ``scope`` for the range.

        Each pool with its staffing, its closed days and the intervals of the appointments that
        hold a unit (confirmed, completed, no show) over its own local days ``first_day`` to
        ``last_day``; ``None`` for an organisation that is missing or outside ``scope``. Times
        only (ADR 0122 step 5).
        """
        ...

    async def read_usage_events(self, after_id: int, limit: int) -> UsageBatch:
        """Return up to ``limit`` facts after ``after_id``, oldest first."""
        ...

    async def usage_state(self) -> UsageState:
        """Return the watermark, the time of the last run and how many facts wait."""
        ...

    async def add_usage_cells(self, cells: Sequence[UsageCell]) -> None:
        """Add ``cells`` to the hourly table: a cell of an existing hour and cut adds to its row."""
        ...

    async def add_staff_cells(self, cells: Sequence[StaffCell]) -> None:
        """Add the team members' cells to ``usage_staff_hour`` (ADR 0117 point 9)."""
        ...

    async def read_staff_cells(
        self, scope: Scope, group_ids: Sequence[int], first_hour: datetime, last_hour: datetime
    ) -> list[StaffCell]:
        """Return the team cells of ``group_ids`` in ``scope`` in the half-open hour range."""
        ...

    async def read_staff_names(self, staff_ids: Sequence[int]) -> dict[int, str]:
        """Return the display name of each of ``staff_ids`` that still has one."""
        ...

    async def advance_usage_watermark(self, last_event_id: int, at: datetime) -> None:
        """Move the watermark and the time of the last run, in the same transaction as the cells."""
        ...

    async def find_unbackfilled(self, after_id: int, limit: int) -> list[BackfillBooking]:
        """Return up to ``limit`` booking rows after ``after_id`` not yet turned into facts."""
        ...

    async def mark_backfilled(self, booking_ids: Sequence[int]) -> None:
        """Record bookings as turned into facts."""
        ...

    async def complete_backfill(self, at: datetime) -> None:
        """Record that every booking has been looked at."""
        ...

    async def usage_cutoff(self, now: datetime) -> datetime:
        """Return the hour live facts start from, or the hour of ``now`` when there are none."""
        ...

    async def prune_usage(
        self, events_before: datetime, hours_before: datetime, limit: int
    ) -> UsagePruned:
        """Delete at most ``limit`` rolled-up facts before ``events_before`` and old hourly rows."""
        ...


class UsageUnitOfWork(Protocol):
    """Opens transactions that carry the rollup's ``UsageStore``."""

    def locked(self) -> AbstractAsyncContextManager[UsageStore]:
        """Open a write transaction."""
        ...

    def read(self) -> AbstractAsyncContextManager[UsageStore]:
        """Open a read transaction."""
        ...


class DigestStore(Protocol):
    """Reads and writes the digest subscriptions and their run records (ADR 0117 point 16)."""

    async def list_subscriptions(
        self, scope: Scope, organisation_slug: str | None = None
    ) -> list[Subscription]:
        """Return the subscriptions inside ``scope``, of one organisation when named."""
        ...

    async def list_all_subscriptions(self) -> list[Subscription]:
        """Return every subscription, for the worker."""
        ...

    async def get_subscription(self, subscription_id: int) -> Subscription | None:
        """Return one subscription, or ``None``."""
        ...

    async def count_subscriptions(self, organisation_id: int) -> int:
        """Return how many subscriptions an organisation has."""
        ...

    async def organisation_id_of(self, slug: str) -> int | None:
        """Return the id of an organisation, or ``None``."""
        ...

    async def group_id_of(self, organisation_id: int, slug: str) -> int | None:
        """Return the id of a group of the organisation, or ``None``."""
        ...

    async def add_subscription(self, subscription: Subscription) -> int:
        """Store a subscription and return its id."""
        ...

    async def delete_subscription(self, subscription_id: int) -> bool:
        """Delete a subscription with its runs; return whether it existed."""
        ...

    async def claim_digest_run(
        self,
        subscription_id: int,
        due_date: date,
        status: RunStatus,
        sent: int,
        skipped: int,
        at: datetime,
    ) -> bool:
        """Record a run; ``False`` when that digest was already run."""
        ...

    async def has_digest_run(self, subscription_id: int, due_date: date) -> bool:
        """Return whether the digest of ``due_date`` was already run."""
        ...

    async def last_digest_run(self, subscription_id: int) -> tuple[date, str, int] | None:
        """Return the due date, status and skipped count of the latest run."""
        ...

    async def get_staff_by_id(self, staff_id: int) -> StaffMember | None:
        """Return the staff record with this row id, or ``None``."""
        ...

    async def digest_zone(self, organisation_id: int, group_id: int | None) -> str | None:
        """Return the time zone a digest runs in, or ``None`` for an organisation without groups."""
        ...

    async def digest_locale(self, organisation_id: int) -> str | None:
        """Return the organisation's default language."""
        ...

    async def list_staff(self, scope: Scope, narrow: StaffFilter) -> list[StaffMember]:
        """Return the staff inside ``scope``, narrowed."""
        ...

    async def get_custom_roles(self) -> list[CustomRole]:
        """Return the custom roles of the installation."""
        ...


class WallboardLinkStore(Protocol):
    """Reads and writes the display links of the wallboard (ADR 0117 point 20, step 14)."""

    async def list_wallboard_links(
        self, scope: Scope, organisation_slug: str
    ) -> list[WallboardLink]:
        """Return the links of one organisation inside ``scope``, newest first."""
        ...

    async def get_wallboard_link(self, link_id: int) -> WallboardLink | None:
        """Return one link, or ``None``."""
        ...

    async def get_wallboard_link_by_token(self, token_hash: str) -> WallboardLink | None:
        """Return the link whose token has this hash, or ``None``."""
        ...

    async def get_wallboard_link_by_session(self, session_hash: str) -> WallboardLink | None:
        """Return the link whose screen session has this hash, or ``None``."""
        ...

    async def add_wallboard_link(self, link: WallboardLink) -> int:
        """Store a link and return its id."""
        ...

    async def consume_wallboard_link(
        self, link_id: int, at: datetime, session_hash: str, pinned_network: str | None
    ) -> bool:
        """Use the link up: ``True`` only for the one request that finds it unused and active."""
        ...

    async def revoke_wallboard_link(self, link_id: int, at: datetime) -> bool:
        """Revoke a link that is not revoked yet; return whether it was."""
        ...

    async def touch_wallboard_link(self, link_id: int, at: datetime, older_than: datetime) -> None:
        """Write *last used* unless it is newer than ``older_than``."""
        ...

    async def mark_wallboard_link_refused(
        self, link_id: int, at: datetime, older_than: datetime
    ) -> bool:
        """Record a refusal unless one was recorded after ``older_than``; ``True`` when written."""
        ...

    async def group_id_in_organisation(self, organisation_id: int, slug: str) -> int | None:
        """Return the id of a group of the organisation, or ``None``."""
        ...


class WallboardLinkUnitOfWork(Protocol):
    """Opens transactions that carry the display links' ``WallboardLinkStore``."""

    def locked(self) -> AbstractAsyncContextManager[WallboardLinkStore]:
        """Open a write transaction."""
        ...

    def read(self) -> AbstractAsyncContextManager[WallboardLinkStore]:
        """Open a read transaction."""
        ...


class DigestUnitOfWork(Protocol):
    """Opens transactions that carry the digest's ``DigestStore``."""

    def locked(self) -> AbstractAsyncContextManager[DigestStore]:
        """Open a write transaction."""
        ...

    def read(self) -> AbstractAsyncContextManager[DigestStore]:
        """Open a read transaction."""
        ...


class StaffAddresses(Protocol):
    """Finds the email address of a staff member when a digest goes out (ADR 0117 point 16).

    The address is the verified ``email`` claim stored at the last login (ADR 0117 step 10b),
    else the bundled identity provider's directory (ADR 0095). A person with neither has none
    and is skipped.
    """

    async def address_of(self, subject: str) -> str | None:
        """Return the address of the staff member with this subject, or ``None``."""
        ...


class UnitOfWork(Protocol):
    """Opens transactions. Leaving the context commits; an exception rolls back."""

    def read(self) -> AbstractAsyncContextManager[Transaction]:
        """Open a read transaction; it never blocks or is blocked by writers."""
        ...

    def locked(self) -> AbstractAsyncContextManager[Transaction]:
        """Open a write transaction holding the database write lock from the start.

        On SQLite this is ``BEGIN IMMEDIATE``: two bookings can never both see the last
        free place. Raises ``DomainError(database_busy)`` if the lock cannot be obtained.
        """
        ...
