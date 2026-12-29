"""A recipient of the alerts counts once it said that they arrive (ADR 0162 step 2)."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from app.domain.alert_model import AlertChannelKind, AlertTarget
from app.domain.alert_recipients import (
    CONFIRMED,
    NEEDED,
    Coverage,
    RecipientCheck,
    RecipientState,
    coverage_of,
    question_due,
    state_of,
)
from app.domain.audit import Outcome
from tests.fakes.alerts import FakeAlertWriter
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeAlertSenders
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import two_organisations
from tests.support.domain import NOW

PERIOD = timedelta(days=180)
WINDOW = timedelta(days=18)
"""A tenth of the period: how long before the end it is asked again, and how long a link works."""


def target(
    address: str = "ops@voorbeeld.nl",
    confirmed_at: datetime | None = None,
    asked_at: datetime | None = None,
    organisation_id: int | None = None,
) -> AlertTarget:
    return AlertTarget(
        None,
        organisation_id,
        AlertChannelKind.EMAIL,
        address,
        confirmed_at=confirmed_at,
        asked_at=asked_at,
    )


class Env:
    """One recipient check on an in-memory database, with what was sent."""

    def __init__(self) -> None:
        self.uow = InMemoryUnitOfWork(two_organisations())
        self.clock = FixedClock(NOW)
        self.senders = FakeAlertSenders()
        self.writer = FakeAlertWriter()
        self.check = RecipientCheck(self.uow, self.clock, self.senders, self.writer, PERIOD)

    async def store(self, new: AlertTarget) -> AlertTarget:
        async with self.uow.locked() as tx:
            return replace(new, id=await tx.add_alert_target(new))

    async def read(self) -> AlertTarget:
        async with self.uow.read() as tx:
            (stored,) = await tx.all_alert_targets()
        return stored

    @property
    def token(self) -> str:
        return self.writer.tokens[-1]


@pytest.fixture
def env() -> Env:
    return Env()


def test_a_recipient_counts_until_the_period_is_over() -> None:
    known = target(confirmed_at=NOW)
    assert state_of(target(), NOW, PERIOD) is RecipientState.UNCONFIRMED
    assert state_of(target(asked_at=NOW), NOW, PERIOD) is RecipientState.ASKED
    assert state_of(target(asked_at=NOW), NOW + WINDOW, PERIOD) is RecipientState.UNCONFIRMED
    assert state_of(known, NOW + PERIOD - timedelta(seconds=1), PERIOD) is RecipientState.CONFIRMED
    assert state_of(known, NOW + PERIOD, PERIOD) is RecipientState.LAPSED


def test_one_mailbox_written_twice_is_one_recipient() -> None:
    both = [target("ops@voorbeeld.nl", NOW), target("OPS@voorbeeld.nl", NOW)]
    assert coverage_of(both, NOW, PERIOD).confirmed == 1
    assert coverage_of([*both, target("b@voorbeeld.nl", NOW)], NOW, PERIOD) == Coverage(NEEDED)
    assert coverage_of([target(), target("b@voorbeeld.nl", NOW)], NOW, PERIOD).confirmed == 1


def test_a_recipient_is_asked_again_before_the_end_and_once_more_at_the_end() -> None:
    opens, ends = NOW + PERIOD - WINDOW, NOW + PERIOD
    known = target(confirmed_at=NOW, asked_at=NOW - timedelta(hours=1))
    assert not question_due(known, opens - timedelta(seconds=1), PERIOD)
    assert question_due(known, opens, PERIOD)
    asked = replace(known, asked_at=opens)
    assert not question_due(asked, ends - timedelta(seconds=1), PERIOD)
    assert question_due(asked, ends, PERIOD)
    assert not question_due(replace(known, asked_at=ends), ends + PERIOD, PERIOD)


def test_who_never_confirmed_is_not_asked_by_itself() -> None:
    assert not question_due(target(), NOW, PERIOD)
    assert not question_due(target(asked_at=NOW), NOW + PERIOD, PERIOD)


async def test_following_the_link_confirms_once_and_is_on_record(env: Env) -> None:
    stored = await env.store(target(organisation_id=1))
    assert await env.check.ask(stored, "nl") is None
    assert env.senders.sent[0][0] == "ops@voorbeeld.nl"
    assert state_of(await env.read(), NOW, PERIOD) is RecipientState.ASKED

    assert await env.check.is_open(env.token)
    assert (await env.read()).confirmed_at is None  # looking at the page confirms nothing
    env.clock.advance(timedelta(hours=1))
    assert await env.check.confirm(env.token)

    assert (await env.read()).confirmed_at == NOW + timedelta(hours=1)
    assert not await env.check.is_open(env.token)
    assert not await env.check.confirm(env.token)  # a link works once
    (event,) = [e for e in env.uow.state.audit if e.action == CONFIRMED]
    assert (event.outcome, event.organisation) == (Outcome.SUCCESS, "demo")
    assert event.detail == f"target:{stored.id},kind:email"


async def test_the_link_is_kept_as_a_hash_only(env: Env) -> None:
    await env.check.ask(await env.store(target()), "nl")
    stored = await env.read()
    assert stored.question_hash
    assert env.token not in repr(stored)
    assert env.token != stored.question_hash
    assert stored.question_hash not in repr(stored)


async def test_an_old_or_unknown_link_confirms_nothing(env: Env) -> None:
    stored = await env.store(target())
    await env.check.ask(stored, "nl")
    first = env.token
    await env.check.ask(stored, "nl")
    assert not await env.check.confirm(first)  # a newer question replaced it
    assert not await env.check.confirm("")
    assert not await env.check.confirm("guess")
    env.clock.advance(WINDOW)
    assert not await env.check.is_open(env.token)
    assert not await env.check.confirm(env.token)
    assert (await env.read()).confirmed_at is None


async def test_a_new_question_keeps_the_confirmation_there_is(env: Env) -> None:
    stored = await env.store(target(confirmed_at=NOW - timedelta(days=1)))
    await env.check.ask(stored, "nl")
    assert state_of(await env.read(), NOW, PERIOD) is RecipientState.CONFIRMED


async def test_a_target_removed_meanwhile_is_not_asked(env: Env) -> None:
    stored = await env.store(target())
    async with env.uow.locked() as tx:
        await tx.delete_alert_target(stored.id or 0)
    assert await env.check.ask(stored, "nl") == "removed"
    assert env.senders.sent == []


async def test_the_worker_asks_who_is_due_once(env: Env) -> None:
    due = await env.store(target(confirmed_at=NOW - PERIOD, asked_at=NOW - PERIOD))
    await env.store(target("new@voorbeeld.nl"))
    async with env.uow.read() as tx:
        seen = await tx.all_alert_targets()
    assert await env.check.ask_again(seen, {None: "nl"}, {None: None}) == 1
    assert [address for address, _ in env.senders.sent] == [due.address]
    # A second worker with the same old view of the targets sends nothing.
    assert await env.check.ask_again(seen, {None: "nl"}, {None: None}) == 0


async def test_a_question_that_cannot_be_sent_is_on_record(env: Env) -> None:
    due = await env.store(target(confirmed_at=NOW - PERIOD, organisation_id=1))
    env.senders.missing = {AlertChannelKind.EMAIL}
    assert await env.check.ask_again([due], {1: "en"}, {1: "demo"}) == 0
    assert await env.check.ask_again([due], {1: "en"}, {1: "demo"}) == 0  # not every minute
    (event,) = env.uow.state.audit
    assert (event.action, event.reason, event.organisation) == (
        "alert.delivery_failed",
        "no_sender",
        "demo",
    )
    assert "ops@" not in event.detail


async def test_a_reminder_that_failed_goes_out_a_day_later_in_the_language(env: Env) -> None:
    due = await env.store(target(confirmed_at=NOW - PERIOD, organisation_id=1))
    env.senders.missing = {AlertChannelKind.EMAIL}
    await env.check.ask_again([due], {1: "en"}, {1: "demo"})
    env.senders.missing = set()
    env.clock.advance(timedelta(days=1))
    assert await env.check.ask_again([await env.read()], {1: "en"}, {1: "demo"}) == 1
    assert env.writer.locales[-1] == "en"


async def test_a_test_alert_that_never_left_changes_nothing(env: Env) -> None:
    stored = await env.store(target())
    await env.check.ask(stored, "nl")
    arrived, before = env.token, await env.read()
    env.clock.advance(timedelta(hours=1))
    env.senders.missing = {AlertChannelKind.EMAIL}
    assert await env.check.ask(stored, "nl") == "no_sender"
    assert await env.read() == before
    assert await env.check.confirm(arrived)


def test_capitals_make_another_room_but_not_another_mailbox() -> None:
    room = AlertTarget(None, None, AlertChannelKind.WEBEX_SPACE, "Y2lzY29zcGFyaw", confirmed_at=NOW)
    other = replace(room, address="y2lzy29zcgfyaw")
    assert coverage_of([room, other], NOW, PERIOD) == Coverage(2)
    assert not coverage_of([room, other], NOW, PERIOD).lacking
    assert coverage_of([room], NOW, PERIOD).lacking
