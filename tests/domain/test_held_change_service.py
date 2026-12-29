"""Proposing, approving, stopping and carrying out a heavy change (ADR 0162 step 4)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain.admin import AdminService
from app.domain.alert_model import AlertChannelKind, AlertTarget
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_change_service import (
    MAX_PER_DAY,
    ApprovalPolicy,
    HeldChangeService,
    HeldChangeWatch,
)
from app.domain.held_changes import ApprovalMode, HeldChange, HeldKind, HeldRequest, HeldState
from app.domain.ports import IntegrationError
from tests.fakes.alerts import FakeAlertWriter
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeAlertSenders
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import two_organisations
from tests.support.admin_site import ORG_ADMIN, SUPER, principal
from tests.support.domain import NOW
from tests.support.heavy_changes import person

SECOND = principal("sub-second", "Tweede", SUPER.roles, frozenset(), frozenset())
REQUEST = HeldRequest("/admin/logging/1/delete", "a=b")
TWO, ONE = ApprovalMode.TWO_PEOPLE, ApprovalMode.ONE_ADMINISTRATOR
KEYS = (b"k" * 32,)


class Env:
    """The service and the watch on one in-memory database."""

    def __init__(self) -> None:
        self.uow = InMemoryUnitOfWork(two_organisations())
        self.clock = FixedClock(NOW)
        self.senders, self.writer = FakeAlertSenders(), FakeAlertWriter()
        self.policy = ApprovalPolicy(ONE, timedelta(hours=24), timedelta(days=7))
        admin = AdminService(self.uow, self.clock)
        self.service = HeldChangeService(self.uow, self.clock, admin, lambda: self.policy, KEYS)
        self.watch = HeldChangeWatch(
            self.uow, self.clock, self.senders, self.writer, lambda: self.policy, KEYS
        )

    async def know(self, *emails: str | None) -> None:
        """Record SUPER and SECOND as staff with these addresses."""
        async with self.uow.locked() as tx:
            for who, email in zip((SUPER, SECOND), emails, strict=True):
                await tx.save_staff(person(who.subject, email))

    async def target(self, address: str, organisation_id: int | None = None) -> None:
        async with self.uow.locked() as tx:
            await tx.add_alert_target(
                AlertTarget(None, organisation_id, AlertChannelKind.EMAIL, address, "outage")
            )

    async def propose(self, mode: ApprovalMode = ONE, organisation: str | None = None) -> int:
        self.policy = replace(self.policy, mode=mode)
        kind = HeldKind.LOG_DESTINATION_DELETE
        return (await self.service.propose(SUPER, kind, organisation, REQUEST)).id or 0

    async def run(self, after: timedelta = timedelta()) -> None:
        self.clock.advance(after + timedelta(minutes=1))
        await self.watch.run()

    def stored(self, change_id: int) -> HeldChange:
        return self.uow.state.held_changes[change_id]

    def events(self) -> list[tuple[str, str]]:
        return [
            (e.action.removeprefix("heavy_change."), e.reason)
            for e in self.uow.state.audit
            if e.action.startswith("heavy_change.")
        ]


@pytest.fixture
def env() -> Env:
    return Env()


async def refused(call: object, code: ErrorCode) -> None:
    with pytest.raises(DomainError) as error:
        await call  # type: ignore[misc]
    assert error.value.code is code


async def test_two_people_another_superuser_approves_and_the_proposer_carries_out(
    env: Env,
) -> None:
    await env.know("a@voorbeeld.nl", "b@voorbeeld.nl")
    waiting = await env.propose(TWO)
    await refused(env.service.claim(SUPER, waiting), ErrorCode.HELD_CHANGE_WAITS)

    await env.service.approve(SECOND, waiting)
    await refused(env.service.claim(SECOND, waiting), ErrorCode.HELD_CHANGE_NOT_YOURS)
    claimed = await env.service.claim(SUPER, waiting)
    await refused(env.service.claim(SUPER, waiting), ErrorCode.HELD_CHANGE_GONE)
    await env.service.finish(claimed)

    assert claimed.request == REQUEST
    assert env.stored(waiting).state is HeldState.CARRIED_OUT
    assert env.stored(waiting).request is None
    assert env.events() == [
        ("proposed", ""),
        ("approved", "second_person"),
        ("carried_out", "second_person"),
    ]


@pytest.mark.parametrize(
    ("approver", "emails"),
    [
        (SUPER, ("a@voorbeeld.nl", "b@voorbeeld.nl")),
        (SECOND, ("a@voorbeeld.nl", "A@voorbeeld.nl")),
        (SECOND, ("a@voorbeeld.nl", None)),
        (SECOND, (None, "b@voorbeeld.nl")),
    ],
)
async def test_the_same_person_or_address_or_an_unknown_one_cannot_approve(
    env: Env, approver: object, emails: tuple[str | None, str | None]
) -> None:
    await env.know(*emails)
    waiting = await env.propose(TWO)

    await refused(env.service.approve(approver, waiting), ErrorCode.APPROVAL_SAME_PERSON)  # type: ignore[arg-type]

    assert env.stored(waiting).state is HeldState.WAITING
    assert env.uow.state.audit[-1].reason == "approval_same_person"


async def test_two_people_never_pass_by_waiting(env: Env) -> None:
    await env.target("ops@voorbeeld.nl")
    waiting = await env.propose(TWO)

    await env.run(timedelta(days=6))
    assert env.stored(waiting).state is HeldState.WAITING
    await env.run(timedelta(days=2))

    assert env.stored(waiting).state is HeldState.LAPSED
    assert env.events()[-1] == ("lapsed", "not_in_time")


async def test_one_administrator_waits_from_the_message_and_is_never_called_two_people(
    env: Env,
) -> None:
    await env.target("ops@voorbeeld.nl")
    waiting = await env.propose()
    await refused(env.service.approve(SECOND, waiting), ErrorCode.HELD_CHANGE_GONE)

    await env.run(timedelta(hours=5))
    assert env.stored(waiting).ripe_at == env.clock.now() + timedelta(hours=24)
    await env.run(timedelta(hours=23))
    await refused(env.service.claim(SUPER, waiting), ErrorCode.HELD_CHANGE_WAITS)
    await env.run(timedelta(hours=1))
    await env.service.finish(await env.service.claim(SUPER, waiting))

    assert env.events() == [
        ("proposed", ""),
        ("approved", "without_second_person"),
        ("carried_out", "without_second_person"),
    ]


async def test_a_wait_nobody_was_told_about_does_not_run(env: Env) -> None:
    await env.target("ops@voorbeeld.nl")
    await env.target("acme@voorbeeld.nl", 1)
    env.senders.error = IntegrationError("unreachable", retryable=True)
    waiting = await env.propose(organisation="demo")

    await env.run()
    assert env.stored(waiting).told_at is None
    assert env.stored(waiting).tries == 1
    env.senders.error = None
    await env.run(timedelta(minutes=1))

    assert env.stored(waiting).told_at == env.clock.now()
    assert env.stored(waiting).tell_at is None
    assert {address for address, _ in env.senders.sent} >= {"ops@voorbeeld.nl", "acme@voorbeeld.nl"}


async def test_the_recipients_are_those_of_the_platform_and_of_the_organisation_once(
    env: Env,
) -> None:
    await env.target("ops@voorbeeld.nl")
    await env.target("demo@voorbeeld.nl", 1)
    await env.target("andere@voorbeeld.nl", 2)
    await env.propose(organisation="demo")

    await env.run()
    await env.run()

    assert sorted(address for address, _ in env.senders.sent) == [
        "demo@voorbeeld.nl",
        "ops@voorbeeld.nl",
    ]


async def test_without_a_recipient_of_the_platform_nothing_is_ever_approved(env: Env) -> None:
    await env.target("demo@voorbeeld.nl", 1)
    waiting = await env.propose(organisation="demo")

    await env.run()
    await env.run(timedelta(days=3))

    assert env.stored(waiting).state is HeldState.WAITING
    assert env.stored(waiting).told_at is None


@pytest.mark.parametrize("mode", [ONE, TWO])
async def test_the_link_in_the_message_stops_it_also_after_the_approval(
    env: Env, mode: ApprovalMode
) -> None:
    await env.know("a@voorbeeld.nl", "b@voorbeeld.nl")
    await env.target("ops@voorbeeld.nl")
    waiting = await env.propose(mode)
    await env.run()
    if mode is TWO:
        await env.service.approve(SECOND, waiting)
    else:
        await env.run(timedelta(hours=24))
    assert env.stored(waiting).state is HeldState.APPROVED
    token = env.writer.tokens[0]

    assert (await env.service.by_link(token)) is not None
    assert await env.service.stop_by_link("0" * 64) is False
    assert await env.service.stop_by_link(token) is True

    assert await env.service.stop_by_link(token) is False
    assert await env.service.by_link(token) is None
    await refused(env.service.claim(SUPER, waiting), ErrorCode.HELD_CHANGE_GONE)
    assert env.events()[-1] == ("stopped", "recipient")


@pytest.mark.parametrize(("who", "reason"), [(SUPER, "proposer"), (SECOND, "superuser")])
async def test_a_superuser_stops_it_in_the_portal(env: Env, who: object, reason: str) -> None:
    waiting = await env.propose()

    await env.service.stop(who, waiting)  # type: ignore[arg-type]

    assert env.events()[-1] == ("stopped", reason)
    await refused(env.service.stop(SUPER, waiting), ErrorCode.HELD_CHANGE_GONE)


async def test_a_change_of_one_administrator_ends_when_two_people_are_asked(env: Env) -> None:
    await env.target("ops@voorbeeld.nl")
    waiting = await env.propose()
    await env.run()
    await env.run(timedelta(hours=24))
    env.policy = replace(env.policy, mode=TWO)

    await refused(env.service.claim(SUPER, waiting), ErrorCode.HELD_CHANGE_GONE)
    await env.run()

    assert env.stored(waiting).state is HeldState.LAPSED


async def test_a_change_of_two_people_still_needs_them_after_the_mode_is_looser(env: Env) -> None:
    await env.target("ops@voorbeeld.nl")
    waiting = await env.propose(TWO)
    env.policy = replace(env.policy, mode=ONE)

    await env.run()
    await env.run(timedelta(hours=30))

    assert env.stored(waiting).state is HeldState.WAITING


async def test_a_refused_change_goes_back_and_can_be_tried_again(env: Env) -> None:
    await env.know("a@voorbeeld.nl", "b@voorbeeld.nl")
    waiting = await env.propose(TWO)
    await env.service.approve(SECOND, waiting)

    await env.service.release(await env.service.claim(SUPER, waiting))

    assert env.stored(waiting).state is HeldState.APPROVED
    assert (await env.service.claim(SUPER, waiting)).request == REQUEST


async def test_a_crash_while_it_was_made_says_that_nobody_knows(env: Env) -> None:
    await env.target("ops@voorbeeld.nl")
    waiting = await env.propose()
    await env.run()
    await env.run(timedelta(hours=24))
    await env.service.claim(SUPER, waiting)
    assert env.stored(waiting).state is HeldState.CARRYING_OUT

    await env.run(timedelta(minutes=5))
    assert env.stored(waiting).request is not None
    await env.run(timedelta(minutes=10))

    assert (env.stored(waiting).state, env.stored(waiting).request) == (HeldState.INTERRUPTED, None)
    assert env.events()[-1] == ("lapsed", "interrupted")


async def test_a_stop_while_it_is_made_is_not_undone(env: Env) -> None:
    await env.know("a@voorbeeld.nl", "b@voorbeeld.nl")
    waiting = await env.propose(TWO)
    await env.service.approve(SECOND, waiting)
    claimed = await env.service.claim(SUPER, waiting)

    await env.service.stop(SECOND, waiting)
    await env.service.release(claimed)

    assert env.stored(waiting).state is HeldState.STOPPED
    await refused(env.service.claim(SUPER, waiting), ErrorCode.HELD_CHANGE_GONE)


async def test_a_flood_of_proposals_ends_also_when_they_are_stopped(env: Env) -> None:
    env.policy = replace(env.policy, mode=TWO)

    async def propose(number: int) -> HeldChange:
        held = HeldRequest(f"/admin/logging/{number}/delete")
        return await env.service.propose(SUPER, HeldKind.LOG_DESTINATION_DELETE, None, held)

    for number in range(MAX_PER_DAY):
        await env.service.stop(SUPER, (await propose(number)).id or 0)
    await refused(propose(99), ErrorCode.HELD_CHANGE_LIMIT)
    env.clock.advance(timedelta(days=1))

    assert (await propose(99)).state is HeldState.WAITING
    assert await env.service.waiting(SUPER) == 1


async def test_the_same_change_twice_is_one(env: Env) -> None:
    assert await env.propose() == await env.propose()
    assert await env.service.waiting(SUPER) == 1
    assert await env.service.waiting(ORG_ADMIN) == 0


async def test_nothing_waits_that_cannot_be_sealed(env: Env) -> None:
    env.uow.state.secrets_available = False

    await refused(env.propose(), ErrorCode.SETTING_NO_KEY)


async def test_only_a_superuser_sees_and_decides(env: Env) -> None:
    waiting = await env.propose(TWO)

    for call in (
        env.service.changes(ORG_ADMIN),
        env.service.approve(ORG_ADMIN, waiting),
        env.service.stop(ORG_ADMIN, waiting),
        env.service.claim(ORG_ADMIN, waiting),
    ):
        await refused(call, ErrorCode.NOT_PERMITTED)


async def test_the_events_name_the_kind_and_the_mode_and_nothing_it_holds(env: Env) -> None:
    waiting = await env.propose(organisation="demo")

    event = env.uow.state.audit[-1]

    assert event.organisation == "demo"
    assert event.detail == (f"change:{waiting},kind:log_destination.delete,mode:one_administrator")
