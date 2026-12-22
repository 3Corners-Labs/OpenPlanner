"""The participant's calendar keeps one event across moves (RFC 5545 UID and SEQUENCE).

Runs the real booking service, the jobs it plans and the runner that composes the mails, and
feeds every ``.ics`` attachment the participant receives to a small calendar that applies them
as a client does (RFC 5546): a ``PUBLISH`` or ``REQUEST`` sets the event, a ``CANCEL`` removes
it, and a part with a lower ``SEQUENCE`` than the one already held is ignored.
"""

from dataclasses import dataclass, field

import pytest

from app.adapters.db.jobs import ClaimedJob
from app.domain import booking_changes
from app.domain.booking import ChangeReason
from app.domain.channels import ChannelKind
from app.domain.errors import DomainError
from app.domain.job_plan import JobType
from app.domain.scheduling import ScheduleRule
from app.domain.services import BookingService
from app.i18n import Translator, load_catalogues
from app.jobs.messages import MessageComposer
from app.jobs.runner import JobRunner
from tests.fakes.clock import FixedClock
from tests.fakes.jobs import FakeQueue
from tests.fakes.messaging import RecordingSender
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import (
    NOW,
    SLOT_0900,
    SLOT_0930,
    TEST_TOKEN_KEY,
    book,
    make_group,
    participant,
    window,
    with_team_invite,
)

PARTICIPANT = "ada@example.org"
TEAM = "team@example.org"


@dataclass(frozen=True)
class Part:
    """The one event of a calendar attachment."""

    method: str
    uid: str
    sequence: int


def _part(ics: bytes) -> Part:
    fields = dict(
        line.split(":", 1) for line in ics.decode().split("\r\n") if ":" in line and line[0] != " "
    )
    return Part(fields["METHOD"], fields["UID"], int(fields["SEQUENCE"]))


@dataclass
class Calendar:
    """A recipient's calendar: per UID the highest sequence seen and whether it is shown."""

    events: dict[str, tuple[int, bool]] = field(default_factory=dict)
    received: list[Part] = field(default_factory=list)

    def apply(self, part: Part) -> None:
        self.received.append(part)
        held = self.events.get(part.uid)
        if held is not None and part.sequence < held[0]:
            return  # an older revision arriving late changes nothing (RFC 5546 §2.1.5)
        self.events[part.uid] = (part.sequence, part.method != "CANCEL")

    @property
    def shown(self) -> int:
        return sum(1 for _, active in self.events.values() if active)


class Mailbox:
    """Runs the booking's planned mail jobs through the real runner and files the calendars."""

    def __init__(self, uow: InMemoryUnitOfWork) -> None:
        self._uow = uow
        self._composer = MessageComposer(
            Translator(load_catalogues()), TEST_TOKEN_KEY, "https://afspraak.example.nl"
        )
        self.sent = RecordingSender()
        self.calendars: dict[str, Calendar] = {}
        self._next = 0

    def _due(self) -> list[ClaimedJob]:
        """Take the planned mails off every booking, as the worker claims them."""
        due = []
        for booking_id, jobs in self._uow.state.jobs.items():
            for planned in jobs:
                if planned.type in _MAILS and planned.channel in (None, ChannelKind.EMAIL):
                    self._next += 1
                    due.append(
                        ClaimedJob(
                            self._next,
                            booking_id,
                            planned.type,
                            planned.channel,
                            planned.pinned_start,
                            1,
                        )
                    )
            self._uow.state.jobs[booking_id] = [j for j in jobs if j.type not in _MAILS]
        return due

    async def deliver(self, jobs: list[ClaimedJob] | None = None) -> list[ClaimedJob]:
        """Run the due mail jobs (or ``jobs``) and return them, for a second delivery."""
        claimed = self._due() if jobs is None else jobs
        before = len(self.sent.sent)
        await JobRunner(
            FakeQueue(list(claimed)), self._uow, FixedClock(NOW), self.sent, self._composer
        ).run_due()
        for message in self.sent.sent[before:]:
            for attachment in message.attachments:
                if attachment.content_type == "text/calendar":
                    self.calendars.setdefault(message.recipient, Calendar()).apply(
                        _part(attachment.data)
                    )
        return claimed

    def calendar(self, recipient: str = PARTICIPANT) -> Calendar:
        return self.calendars.setdefault(recipient, Calendar())


_MAILS = frozenset(
    {
        JobType.SEND_CONFIRMATION,
        JobType.SEND_CHANGE,
        JobType.SEND_CANCELLATION,
        JobType.SEND_REBOOK_REQUEST,
        JobType.SEND_TEAM_INVITE,
        JobType.SEND_TEAM_CANCEL,
    }
)


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    state = State()
    state.groups[1] = make_group(id=1, slug="balie")
    state.rules[1] = [ScheduleRule(weekday=0, window=window(capacity=1))]
    return InMemoryUnitOfWork(state)


def _service(uow: InMemoryUnitOfWork) -> BookingService:
    return BookingService(uow, FixedClock(NOW), TEST_TOKEN_KEY, treatment_buffer=0)


async def test_confirm_move_move_cancel_keeps_one_event_with_a_rising_sequence(
    uow: InMemoryUnitOfWork,
) -> None:
    service, mailbox = _service(uow), Mailbox(uow)
    shown = []

    receipt = await book(service)
    await mailbox.deliver()
    shown.append(mailbox.calendar().shown)
    receipt = await service.reschedule(receipt.management_token, SLOT_0930)
    await mailbox.deliver()
    shown.append(mailbox.calendar().shown)
    receipt = await service.reschedule(receipt.management_token, SLOT_0900)
    await mailbox.deliver()
    shown.append(mailbox.calendar().shown)
    await service.cancel(receipt.management_token)
    await mailbox.deliver()
    shown.append(mailbox.calendar().shown)

    parts = mailbox.calendar().received
    assert shown == [1, 1, 1, 0]
    assert [p.method for p in parts] == ["PUBLISH", "PUBLISH", "PUBLISH", "CANCEL"]
    assert len({p.uid for p in parts}) == 1
    assert [p.sequence for p in parts] == [0, 1, 2, 3]


async def test_a_second_or_late_delivery_reuses_its_revision_and_changes_nothing(
    uow: InMemoryUnitOfWork,
) -> None:
    service, mailbox = _service(uow), Mailbox(uow)
    receipt = await book(service)
    first = await mailbox.deliver()
    receipt = await service.reschedule(receipt.management_token, SLOT_0930)
    moved = await mailbox.deliver()

    await mailbox.deliver(moved)  # the same mail delivered twice
    await mailbox.deliver(first)  # the confirmation of the old booking arriving late

    parts = mailbox.calendar().received
    assert [p.sequence for p in parts] == [0, 1, 1]
    assert mailbox.calendar().shown == 1


async def test_a_move_that_fails_leaves_the_identity_alone(uow: InMemoryUnitOfWork) -> None:
    service, mailbox = _service(uow), Mailbox(uow)
    receipt = await book(service)
    await book(service, SLOT_0930, contact=participant(1))  # the only place at 09:30
    await mailbox.deliver()
    before = dict(uow.state.bookings)

    with pytest.raises(DomainError):
        await service.reschedule(receipt.management_token, SLOT_0930)  # full: rolled back

    assert uow.state.bookings == before
    await service.cancel(receipt.management_token)
    await mailbox.deliver()
    assert [p.sequence for p in mailbox.calendar().received] == [0, 1]
    assert mailbox.calendar().shown == 0


async def test_a_new_time_after_a_planners_request_shows_the_event_again(
    uow: InMemoryUnitOfWork,
) -> None:
    service, mailbox = _service(uow), Mailbox(uow)
    receipt = await book(service)
    await mailbox.deliver()
    async with uow.locked() as tx:  # the planner asks for a new time: the event is removed
        await booking_changes.request_rebook(
            tx,
            receipt.booking,
            uow.state.groups[1],
            NOW,
            reason=ChangeReason.STAFFING,
            rebook_days=7,
            reminder_days=1,
        )
    await mailbox.deliver()
    assert mailbox.calendar().shown == 0

    await service.reschedule(receipt.management_token, SLOT_0930)
    await mailbox.deliver()

    parts = mailbox.calendar().received
    assert [(p.method, p.sequence) for p in parts] == [
        ("PUBLISH", 0),
        ("CANCEL", 1),
        ("PUBLISH", 2),
    ]
    assert len({p.uid for p in parts}) == 1
    assert mailbox.calendar().shown == 1


async def test_the_uid_is_the_one_the_first_booking_was_sent(
    uow: InMemoryUnitOfWork,
) -> None:
    """A booking stored before this change reads as its own origin: its UID stays as sent."""
    service, mailbox = _service(uow), Mailbox(uow)
    receipt = await book(service)
    first = receipt.booking.id
    await mailbox.deliver()

    moved = await service.reschedule(receipt.management_token, SLOT_0930)
    await mailbox.deliver()
    await service.cancel(moved.management_token)
    await mailbox.deliver()

    parts = mailbox.calendar().received
    assert {p.uid for p in parts} == {f"booking-{first}@afspraak.example.nl"}
    assert [p.sequence for p in parts] == [0, 1, 2]
    assert mailbox.calendar().shown == 0


async def test_the_team_invite_keeps_its_own_event_apart_from_the_participants(
    uow: InMemoryUnitOfWork,
) -> None:
    uow.state.groups[1] = with_team_invite(uow.state.groups[1])
    service, mailbox = _service(uow), Mailbox(uow)
    receipt = await book(service)
    await mailbox.deliver()
    receipt = await service.reschedule(receipt.management_token, SLOT_0930)
    await mailbox.deliver()

    participant, team = mailbox.calendar(PARTICIPANT), mailbox.calendar(TEAM)
    assert participant.shown == 1
    assert not {p.uid for p in participant.received} & {p.uid for p in team.received}
    assert all(p.method == "REQUEST" or p.method == "CANCEL" for p in team.received)


async def test_each_booking_of_a_move_keeps_its_own_management_token(
    uow: InMemoryUnitOfWork,
) -> None:
    service = _service(uow)
    first = await book(service)
    moved = await service.reschedule(first.management_token, SLOT_0930)

    assert moved.management_token != first.management_token
    assert moved.booking.token_hash != first.booking.token_hash
    assert (await service.find(first.management_token)).booking.id == first.booking.id
    assert (await service.find(moved.management_token)).booking.id == moved.booking.id
