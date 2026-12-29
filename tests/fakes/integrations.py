"""Fakes of the integration ports: they record what they were asked, answer or fail on demand.

The Webex and WxCC adapters (video, dispatch, probes, checks) and the request log those
adapters report every call to (ADR 0068).
"""

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from app.adapters.group_check import WxccSide
from app.adapters.webex_meetings import WebexMeetings
from app.adapters.webhook_checks import WebhookSide
from app.domain.alert_model import AlertChannelKind, AlertTarget, RenderedAlert
from app.domain.booking import MeetingRef
from app.domain.calls import (
    CallState,
    ContactCenterTask,
    EventKind,
    MeetingRequest,
    MeetingStatus,
    ParticipantMessage,
    TaskSnapshot,
    TaskState,
)
from app.domain.checks import Finding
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
    Found,
    GroupNeeds,
    Inventory,
    ObjectKind,
    ProvisioningValues,
    Wanted,
)
from app.domain.guest_access import GuestAccess
from app.domain.networks import NetworkList
from app.domain.ports import (
    ContactCenterDispatcher,
    IntegrationError,
    OwnConnection,
    RequestRecord,
    VideoProvider,
)
from app.domain.scheduling import Group
from app.domain.webex_connection import MovePlan, WebexConnection, WebexConnectionChange
from app.domain.webhook_secrets import OVERLAP_MAX, WebhookSecrets, rotated, settled

GUEST_EXPIRES = datetime(2026, 1, 1, 18, tzinfo=UTC)
"""When the fake's guest tokens expire."""


class FakeVideo:
    def __init__(self) -> None:
        self.created: list[MeetingRequest] = []
        self.deleted: list[tuple[str, str]] = []
        self.error: IntegrationError | None = None
        self.polled: list[tuple[str, str]] = []
        self.statuses: dict[str, MeetingStatus] = {}
        self.status_error: IntegrationError | None = None
        self.guests: list[tuple[str, str]] = []
        self.guest_error: IntegrationError | None = None
        self.before_create: Callable[[], Awaitable[None]] | None = None
        """Run once, as the next meeting is made: what happens elsewhere meanwhile (a race)."""

    async def create_meeting(self, request: MeetingRequest) -> MeetingRef:
        if self.error:
            raise self.error
        if self.before_create is not None:
            step, self.before_create = self.before_create, None
            await step()
        self.created.append(request)
        return MeetingRef(
            f"meeting-{len(self.created)}", f"https://site.webex.com/m/{len(self.created)}"
        )

    async def delete_meeting(self, meeting_id: str, host_email: str) -> None:
        if self.error:
            raise self.error
        self.deleted.append((meeting_id, host_email))

    async def meeting_status(self, meeting_id: str, host_email: str) -> MeetingStatus:
        self.polled.append((meeting_id, host_email))
        if self.status_error:
            raise self.status_error
        return self.statuses.get(meeting_id, MeetingStatus(CallState.SCHEDULED))

    async def guest_access(self, subject: str, display_name: str) -> GuestAccess:
        if self.guest_error:
            raise self.guest_error
        self.guests.append((subject, display_name))
        return GuestAccess(f"guest-token-{len(self.guests)}", GUEST_EXPIRES)


def webex_cc(dispatcher: "FakeDispatcher") -> dict[ContactCenterKind, ContactCenterDispatcher]:
    """Return ``dispatcher`` as the application's dispatcher of Webex Contact Center."""
    return {ContactCenterKind.WEBEX_CC: dispatcher}


class FakeDispatcher:
    def __init__(self) -> None:
        self.items: list[ContactCenterTask] = []
        self.error: IntegrationError | None = None
        self.ended: list[str] = []
        self.end_error: IntegrationError | None = None
        self.marked: list[tuple[str, str]] = []
        self.mark_error: IntegrationError | None = None
        self.read: list[str] = []
        self.snapshots: dict[str, TaskSnapshot] = {}
        self.read_error: IntegrationError | None = None
        self.kinds: list[TaskKind] = []
        """The kind of every task created, in order (ADR 0123 step 7a)."""
        self.appended: list[tuple[str, ParticipantMessage]] = []
        """The messages appended to conversation tasks, once per message identifier."""
        self.append_error: IntegrationError | None = None

    async def create_task(self, task: ContactCenterTask) -> str:
        if self.error:
            raise self.error
        self.items.append(task)
        self.kinds.append(task.task_kind)
        return f"task-{len(self.items)}"

    async def append_message(
        self,
        task: ContactCenterTaskRef,
        message: ParticipantMessage,
        routing: ContactCenterRouting | None,
    ) -> None:
        if self.append_error:
            raise self.append_error
        if task.task_kind is not TaskKind.CONVERSATION:
            raise IntegrationError("not_ready", retryable=False)
        if all(m.message_id != message.message_id for _, m in self.appended):
            self.appended.append((task.id, message))  # the platform takes one id as one message

    async def end_task(self, task_id: str) -> None:
        if self.end_error:
            raise self.end_error
        self.ended.append(task_id)

    async def mark_cancelled(
        self, task_id: str, reference: str, routing: ContactCenterRouting | None
    ) -> None:
        if self.mark_error:
            raise self.mark_error
        self.marked.append((task_id, reference))

    async def read_task(self, task_id: str) -> TaskSnapshot:
        self.read.append(task_id)
        if self.read_error:
            raise self.read_error
        return self.snapshots.get(task_id, TaskSnapshot(TaskState.NONE))


class FakeProbes:
    """``ProbeRegistry`` in memory: events arrive as scripted, one per look (ADR 0082)."""

    def __init__(self, arriving: list[EventKind] | None = None) -> None:
        self.opened: list[str] = []
        self.noted: list[tuple[str, EventKind]] = []
        self.arriving = list(arriving or [])
        """Events handed out one per ``events`` call, as if the webhook brought them."""
        self._task_id: str | None = None
        self._events: list[EventKind] = []

    async def open(self, task_id: str, at: datetime) -> None:
        self.opened.append(task_id)
        self._task_id, self._events = task_id, []

    async def note(self, task_id: str, kind: EventKind, at: datetime) -> bool:
        if task_id != self._task_id:
            return False
        self.noted.append((task_id, kind))
        self._events.append(kind)
        return True

    async def events(self, task_id: str) -> tuple[EventKind, ...]:
        if task_id != self._task_id:
            return ()
        if self.arriving:
            self._events.append(self.arriving.pop(0))
        return tuple(self._events)


class FakeChecker:
    """``IntegrationChecker`` that returns fixed findings and remembers what it was asked."""

    def __init__(self, findings: Sequence[Finding], error: Exception | None = None) -> None:
        self.findings = list(findings)
        self.error = error
        self.calls: list[tuple[str, list[str]]] = []
        self.organisations: list[str] = []
        self.reached = True

    async def check_group(
        self, group: Group, peers: Sequence[Group], *, organisation: str
    ) -> list[Finding] | None:
        self.calls.append((group.slug, sorted(p.slug for p in peers)))
        self.organisations.append(organisation)
        if self.error is not None:
            raise self.error
        return self.findings if self.reached else None


class FakeRequestLog:
    """``RequestLog`` that keeps every record it was given; with ``error`` it raises (ADR 0068)."""

    def __init__(self, error: Exception | None = None) -> None:
        self.records: list[RequestRecord] = []
        self.error = error

    async def record(self, record: RequestRecord) -> None:
        if self.error is not None:
            raise self.error
        self.records.append(record)


class FakeAlertSender:
    """``AlertSender`` that keeps what it was asked to send, or fails with ``error``."""

    def __init__(
        self,
        sent: list[tuple[str, RenderedAlert]],
        error: IntegrationError | None,
        *,
        hangs: bool = False,
    ) -> None:
        self.hangs = hangs
        self.sent = sent
        self.error = error

    async def send(self, address: str, alert: RenderedAlert) -> None:
        if self.hangs:
            await asyncio.Event().wait()
        if self.error:
            raise self.error
        self.sent.append((address, alert))


class FakeAlertSenders:
    """``AlertSenders`` in memory: every target has a sender unless its kind is switched off.

    With ``bots`` it notes in ``tokens`` which bot token was stored at each ask.
    """

    def __init__(self, bots: "FakeBotTokens | None" = None) -> None:
        self.bots = bots
        self.tokens: list[str | None] = []
        self.sent: list[tuple[str, RenderedAlert]] = []
        self.error: IntegrationError | None = None
        self.missing: set[AlertChannelKind] = set()
        self.unreadable = False
        self.hangs = False

    async def sender(self, target: AlertTarget) -> FakeAlertSender | None:
        if self.unreadable:
            raise IntegrationError("secret_unreadable", retryable=False)
        if self.bots is not None:
            self.tokens.append(self.bots.tokens.get(target.organisation_id))
        if target.kind in self.missing:
            return None
        return FakeAlertSender(self.sent, self.error, hangs=self.hangs)


class FakeBotTokens:
    """``BotTokenStore`` in memory."""

    def __init__(self) -> None:
        self.tokens: dict[int | None, str] = {}

    async def has_token(self, organisation_id: int | None) -> bool:
        return organisation_id in self.tokens

    async def save(self, organisation_id: int | None, token: str | None, now: datetime) -> None:
        if token:
            self.tokens[organisation_id] = token
        else:
            self.tokens.pop(organisation_id, None)


class FakeSecrets:
    """The encrypted credential store (``CredentialStore``) in memory, for the bot tokens."""

    def __init__(self) -> None:
        self.values: dict[str, dict[str, object]] = {}

    async def get(self, name: str) -> dict[str, object] | None:
        return self.values.get(name)

    async def get_many(self, names: Sequence[str]) -> dict[str, dict[str, object]]:
        return {name: self.values[name] for name in names if name in self.values}

    async def put(self, name: str, value: dict[str, object], now: datetime) -> None:
        self.values[name] = value

    async def delete(self, name: str) -> None:
        self.values.pop(name, None)

    async def update(
        self,
        name: str,
        change: Callable[[dict[str, object] | None], dict[str, object] | None],
        now: datetime,
    ) -> bool:
        value = change(self.values.get(name))
        if value is None:
            return False
        self.values[name] = value
        return True


class FakeContactCenterConnections:
    """``ContactCenterConnections`` in memory: the views and a counter of rotations."""

    def __init__(self) -> None:
        self.connections: dict[int, OrganisationConnection] = {}
        self.rotations = 0
        self.secretless: set[int] = set()
        """Organisations whose record has no webhook secret."""
        self.unreadable: set[int] = set()
        """Organisations whose stored list cannot be read (until a save replaces it)."""
        self.secrets: dict[int, WebhookSecrets] = {}
        """The webhook secrets per organisation once rotated (``secret-of-{id}`` before that)."""
        self.message_secrets_held: dict[int, WebhookSecrets] = {}
        """The secrets of the message address per organisation, once made."""
        self.message_makes = 0

    async def get(self, organisation_id: int) -> OrganisationConnection | None:
        shown = self.connections.get(organisation_id)
        if shown is not None and organisation_id in self.unreadable:
            shown = replace(shown, allowed_networks=NetworkList(unreadable=True))
        held = self.secrets.get(organisation_id)
        if shown is not None and held is not None:
            shown = replace(shown, has_previous_webhook_secret=held.previous is not None)
        messages = self.message_secrets_held.get(organisation_id)
        if shown is not None and messages is not None:
            shown = replace(
                shown,
                message_secret_at=messages.rotated_at,
                has_previous_message_secret=messages.previous is not None,
            )
        return shown

    async def save(self, organisation_id: int, change: ConnectionChange, now: datetime) -> None:
        old = self.connections.get(organisation_id)
        if change.allowed_networks is not None:
            self.unreadable.discard(organisation_id)
        self.connections[organisation_id] = OrganisationConnection(
            change.kind,
            change.api_base_url,
            change.client_id,
            has_client_secret=bool(change.client_secret)
            or (not change.drop_own_secrets and bool(old and old.has_client_secret)),
            has_refresh_token=bool(change.refresh_token)
            or (not change.drop_own_secrets and bool(old and old.has_refresh_token)),
            webhook_secret_at=old.webhook_secret_at if old else now,
            allowed_networks=(
                NetworkList(change.allowed_networks)
                if change.allowed_networks is not None
                else (old.allowed_networks if old else NetworkList())
            ),
            inbound_enabled=old.inbound_enabled if old else True,
        )

    async def set_inbound_enabled(self, organisation_id: int, enabled: bool, now: datetime) -> None:
        old = self.connections.get(organisation_id)
        if old is not None:
            self.connections[organisation_id] = replace(old, inbound_enabled=enabled)

    async def set_registration(
        self, organisation_id: int, state: Registration | None, now: datetime
    ) -> None:
        old = self.connections.get(organisation_id)
        if old is not None:
            self.connections[organisation_id] = replace(old, registration=state)

    async def rotate_webhook_secret(self, organisation_id: int, now: datetime) -> None:
        old = self.connections.get(organisation_id)
        if old is not None:
            held = self.secrets.get(organisation_id) or WebhookSecrets(
                f"secret-of-{organisation_id}", None, old.webhook_secret_at
            )
            self.rotations += 1
            self.secrets[organisation_id] = rotated(
                held, f"secret-of-{organisation_id}-r{self.rotations}", now
            )
            self.connections[organisation_id] = replace(old, webhook_secret_at=now)

    async def make_message_secret(self, organisation_id: int, now: datetime) -> str | None:
        if organisation_id not in self.connections:
            return None
        self.message_makes += 1
        new = f"message-secret-of-{organisation_id}-m{self.message_makes}"
        self.message_secrets_held[organisation_id] = rotated(
            self.message_secrets_held.get(organisation_id), new, now
        )
        return new

    async def message_secrets(
        self, organisation_id: int, kind: ContactCenterKind
    ) -> WebhookSecrets | None:
        shown = self.connections.get(organisation_id)
        if shown is None or shown.kind is not kind:
            return None
        return self.message_secrets_held.get(organisation_id)

    async def drop_expired_previous(
        self, organisation_ids: Sequence[int], now: datetime, overlap: timedelta
    ) -> int:
        removed = 0
        for organisation_id in organisation_ids:
            held = self.secrets.get(organisation_id)
            if held is not None and held.previous is not None:
                after = settled(held, now, overlap)
                if after.previous is None:
                    self.secrets[organisation_id] = after
                    removed += 1
        return removed

    async def delete(self, organisation_id: int) -> None:
        self.connections.pop(organisation_id, None)

    async def paused(self, organisation_ids: Sequence[int]) -> dict[int, ContactCenterKind]:
        return {
            i: c.kind
            for i in organisation_ids
            if (c := self.connections.get(i)) is not None and not c.inbound_enabled
        }

    async def webhook_secret(self, organisation_id: int, kind: ContactCenterKind) -> str | None:
        shown = self.connections.get(organisation_id)
        if organisation_id in self.secretless or shown is None or shown.kind is not kind:
            return None
        held = self.secrets.get(organisation_id)
        return held.current if held is not None else f"secret-of-{organisation_id}"

    async def webhook_secrets(
        self, organisation_id: int, kind: ContactCenterKind
    ) -> WebhookSecrets | None:
        current = await self.webhook_secret(organisation_id, kind)
        if current is None:
            return None
        held = self.secrets.get(organisation_id)
        if held is not None:
            return settled(held, datetime.now(UTC), OVERLAP_MAX)
        shown = self.connections[organisation_id]
        return WebhookSecrets(current, None, shown.webhook_secret_at)


class FakeOrganisationDispatchers:
    """``OrganisationConnections`` in memory: per organisation id its dispatcher, or ``None``;
    registering answers ``outcome`` and is remembered."""

    def __init__(
        self,
        own: dict[int, ContactCenterDispatcher | None] | None = None,
        outcome: Registration = Registration.REGISTERED,
    ) -> None:
        self.connections = own or {}
        self.outcome = outcome
        self.registered: list[tuple[int, str]] = []
        self.videos: dict[int, VideoProvider] = {}

    async def register(self, organisation_id: int, organisation: str) -> Registration:
        self.registered.append((organisation_id, organisation))
        return self.outcome

    async def own(self, organisation_id: int, kind: ContactCenterKind) -> OwnConnection | None:
        if organisation_id not in self.connections:
            return None
        return OwnConnection(self.connections[organisation_id])

    async def video(self, organisation_id: int) -> VideoProvider | None:
        """Return the organisation's own meetings from ``videos``, or ``None``."""
        return self.videos.get(organisation_id)


class FakeWebexConnections:
    """``WebexConnections`` in memory (ADR 0131): the views, and which organisations adopt.

    ``unmoved`` holds the organisations whose ``webex_cc`` contact-center record has OAuth
    fields not moved yet; ``move`` makes a connection for them once and marks them moved.
    """

    def __init__(self) -> None:
        """Start without connections."""
        self.connections: dict[int, WebexConnection] = {}
        self.unmoved: set[int] = set()
        self.deleted: list[int] = []
        self.secrets: dict[int, WebhookSecrets] = {}
        self.swept: list[tuple[list[int], timedelta]] = []

    async def get(self, organisation_id: int) -> WebexConnection | None:
        """Return the stored view."""
        return self.connections.get(organisation_id)

    async def save(
        self, organisation_id: int, change: WebexConnectionChange, now: datetime
    ) -> None:
        """Keep what the sealed record would say about the change."""
        stored = self.connections.get(organisation_id)
        moves = stored is not None and (
            (stored.client_id, stored.api_base_url) != (change.client_id, change.api_base_url)
        )
        self.connections[organisation_id] = WebexConnection(
            change.client_id,
            change.api_base_url,
            bool(change.client_secret) or bool(stored and stored.has_client_secret),
            bool(change.refresh_token) or bool(stored and stored.has_refresh_token),
            inbound_enabled=stored.inbound_enabled if stored else True,
        )
        if moves or organisation_id not in self.secrets:
            self.secrets[organisation_id] = WebhookSecrets(f"made-{organisation_id}", None, now)
        self._show(organisation_id)

    async def delete(self, organisation_id: int) -> None:
        """Forget the connection."""
        self.connections.pop(organisation_id, None)
        self.deleted.append(organisation_id)

    async def move_plan(self, organisation_id: int) -> MovePlan:
        """Make for an unmoved organisation without a connection, mark for one with."""
        if organisation_id not in self.unmoved:
            return MovePlan.NOTHING
        return MovePlan.MARK if organisation_id in self.connections else MovePlan.MAKE

    async def move(self, organisation_id: int, plan: MovePlan, now: datetime) -> None:
        """Carry out the plan: a connection for ``MAKE``, the mark for both."""
        if plan is MovePlan.MAKE:
            self.connections[organisation_id] = WebexConnection("adopted", None, True, True)
        if plan is not MovePlan.NOTHING:
            self.unmoved.discard(organisation_id)

    async def webhook_secrets(self, organisation_id: int) -> WebhookSecrets | None:
        """Return the address's secrets, as the sealed record holds them."""
        return self.secrets.get(organisation_id)

    async def ensure_webhook_secret(self, organisation_id: int, now: datetime) -> bool:
        """Make a secret for a connection without one."""
        if organisation_id not in self.connections:
            return False
        if organisation_id not in self.secrets:
            self.secrets[organisation_id] = WebhookSecrets(f"made-{organisation_id}", None, now)
            self._show(organisation_id)
        return True

    async def rotate_webhook_secret(self, organisation_id: int, now: datetime) -> bool:
        """Rotate by the domain's rule."""
        if organisation_id not in self.connections:
            return False
        current = self.secrets.get(organisation_id)
        count = len(self.secrets) + 1 + (len(current.current) if current else 0)
        self.secrets[organisation_id] = rotated(current, f"rotated-{count}", now)
        self._show(organisation_id)
        return True

    async def set_inbound_enabled(self, organisation_id: int, enabled: bool, now: datetime) -> None:
        """Pause or resume the stored view."""
        stored = self.connections.get(organisation_id)
        if stored is not None:
            self.connections[organisation_id] = replace(stored, inbound_enabled=enabled)

    async def drop_expired_previous(
        self, organisation_ids: Sequence[int], now: datetime, overlap: timedelta
    ) -> int:
        """Remember the sweep; drop the previous secrets whose overlap ended."""
        self.swept.append((list(organisation_ids), overlap))
        dropped = 0
        for organisation_id in organisation_ids:
            secrets = self.secrets.get(organisation_id)
            if secrets is not None and secrets.previous is not None:
                if secrets.previous_valid_until(now, overlap) is None:
                    self.secrets[organisation_id] = replace(secrets, previous=None)
                    dropped += 1
        return dropped

    def _show(self, organisation_id: int) -> None:
        """Let the view say what the record now holds."""
        stored = self.connections[organisation_id]
        secrets = self.secrets[organisation_id]
        self.connections[organisation_id] = replace(
            stored,
            webhook_secret_at=secrets.rotated_at,
            has_previous_webhook_secret=secrets.previous is not None,
        )


class FakeOrganisationWebhooks:
    """``OrganisationWebhooks`` that remembers each registration and answers ``outcome``."""

    def __init__(
        self, outcome: Registration = Registration.REGISTERED, side: WebhookSide | None = None
    ) -> None:
        """Answer ``outcome`` to every registration and ``side`` for every organisation."""
        self.outcome = outcome
        self.side_of = side
        self.calls: list[tuple[int, str, tuple[str, ...]]] = []

    async def side(self, organisation_id: int, organisation: str) -> WebhookSide | None:
        """Return the organisation's webhook side, as set."""
        return self.side_of

    async def register_meetings(
        self,
        organisation_id: int,
        organisation: str,
        hosts: Sequence[str],
    ) -> Registration:
        """Remember the call."""
        self.calls.append((organisation_id, organisation, tuple(hosts)))
        return self.outcome


class FakeReports:
    """The report store's ``delete`` (``CheckReports``), remembered."""

    def __init__(self) -> None:
        """Start without deletions."""
        self.deleted: list[str] = []

    async def delete(self, name: str) -> None:
        """Remember the name."""
        self.deleted.append(name)


class FakeCheckSides:
    """``CheckSides`` in memory: some organisations' own meetings and own contact centers."""

    def __init__(
        self, meetings: dict[int, WebexMeetings], wxcc: dict[int, WxccSide] | None = None
    ) -> None:
        self.meetings = meetings
        self.wxcc = wxcc or {}
        self.asked: list[int] = []

    async def video(self, organisation_id: int) -> WebexMeetings | None:
        self.asked.append(organisation_id)
        return self.meetings.get(organisation_id)

    async def wxcc_side(self, organisation_id: int) -> WxccSide | None:
        return self.wxcc.get(organisation_id)


class FakeProvisioning:
    """``ContactCenterProvisioning`` in memory (ADR 0132): one object per group, a set inventory.

    ``wanted`` asks one team per group (``{prefix}_{slug}``) and one skill per code; the tenant
    holds ``held``. ``failure`` makes ``inventory`` raise it; ``signed_in`` off answers ``None``;
    ``extra`` is wanted on top, whatever the groups. Its writer (step 2) records each create in
    ``created`` (kind, name and the ids it was given), answers ``id-<name>`` and refuses the
    names in ``refuse`` with ``rejected_400``. A name in ``lost`` is made (the tenant holds it
    with id ``late-<name>``) but answered as a timeout, so its outcome is unknown.

    *Remove* (step 4) deletes from ``held`` by id and records it in ``deleted``; an id in
    ``refuse_delete`` answers ``rejected_409``, one in ``lost_delete`` is deleted but answered as
    a timeout, one in ``unknown_delete`` is kept but answered as a 404 (an address the platform
    does not know), one in ``unexportable`` has no document. ``export_flow`` answers the flow's name
    as JSON and records the id in ``exported``.
    """

    def __init__(self, held: Inventory | None = None, extra: tuple[Wanted, ...] = ()) -> None:
        self.held = held or Inventory()
        self.extra = extra
        self.failure: IntegrationError | None = None
        self.signed_in = True
        self.read: list[int] = []
        self.asked: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = []
        self.needs: list[GroupNeeds] = []
        self.created: list[tuple[ObjectKind, str, dict[tuple[ObjectKind, str], str]]] = []
        self.values: list[ProvisioningValues] = []
        self.refuse: set[str] = set()
        self.lost: set[str] = set()
        self.deleted: list[tuple[ObjectKind, str]] = []
        self.exported: list[str] = []
        self.refuse_delete: set[str] = set()
        self.lost_delete: set[str] = set()
        self.unknown_delete: set[str] = set()
        self.unexportable: set[str] = set()

    def supports(self, kind: ContactCenterKind) -> bool:
        return kind is ContactCenterKind.WEBEX_CC

    def wanted(
        self, prefix: str, groups: Sequence[GroupNeeds], skill_codes: Sequence[str]
    ) -> tuple[Wanted, ...]:
        self.asked.append((prefix, tuple(g.slug for g in groups), tuple(skill_codes)))
        self.needs = list(groups)
        skills = [
            Wanted(ObjectKind.SKILL, f"{prefix}_{code}", f"{prefix}_{code}".casefold())
            for code in skill_codes
        ]
        teams = [
            Wanted(
                ObjectKind.TEAM,
                f"{prefix}_{g.slug}",
                f"{prefix}_{g.slug}".casefold(),
                "",
                (g.slug,),
            )
            for g in groups
        ]
        return (*teams, *skills, *self.extra)

    async def inventory(self, organisation_id: int) -> Inventory | None:
        self.read.append(organisation_id)
        if self.failure is not None:
            raise self.failure
        return self.held if self.signed_in else None

    async def writer(self, organisation_id: int, organisation: str) -> "FakeProvisioning | None":
        return self if self.signed_in else None

    async def create(
        self, item: Wanted, ids: Mapping[tuple[ObjectKind, str], str], values: ProvisioningValues
    ) -> str:
        self.created.append((item.kind, item.name, dict(ids)))
        self.values.append(values)
        if item.name in self.refuse:
            raise IntegrationError("rejected_400", retryable=False, reason="name taken")
        if item.name in self.lost:
            made = Found(item.kind, item.name, item.name.casefold(), ident=f"late-{item.name}")
            self.held = Inventory((*self.held.found, made), self.held.unreadable)
            raise IntegrationError("unreachable", retryable=True, ambiguous=True)
        return f"id-{item.name}"

    async def export_flow(self, platform_id: str) -> str:
        if platform_id in self.unexportable:
            raise IntegrationError("export_refused", retryable=False)
        self.exported.append(platform_id)
        name = next(f.name for f in self.held.found if f.ident == platform_id)
        return json.dumps({"name": name})

    async def delete(self, kind: ObjectKind, platform_id: str) -> None:
        if platform_id in self.refuse_delete:
            raise IntegrationError("rejected_409", retryable=False, reason="still in use")
        if platform_id in self.unknown_delete:
            raise IntegrationError("rejected_404", retryable=False, ambiguous=True)
        self.deleted.append((kind, platform_id))
        kept = tuple(f for f in self.held.found if (f.kind, f.ident) != (kind, platform_id))
        self.held = Inventory(kept, self.held.unreadable)
        if platform_id in self.lost_delete:
            raise IntegrationError("unreachable", retryable=True, ambiguous=True)
