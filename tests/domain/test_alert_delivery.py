"""Alerts delivered to email addresses and Webex spaces (ADR 0082 points 9 and 10)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from app.domain import audit
from app.domain.activity_alert import REVEALS_ALERT
from app.domain.admin import AdminService
from app.domain.alert_delivery import (
    MAX_TARGETS,
    RETRY_AFTER,
    Action,
    AlertNotifier,
    AlertTargetService,
    outcome,
    recipients,
    step,
)
from app.domain.alert_farewell import DELIVERY_FAILED, LAST_ALERT
from app.domain.alert_model import AlertChannelKind, AlertTarget, DeliveryState
from app.domain.alerts import BOOKING_WAVE_EVENT, BOOKING_WAVE_REASON, Alert, AlertLevel
from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Outcome, Source
from app.domain.authorization import Role
from app.domain.connection_health import HEALTH_EVENT
from app.domain.errors import DomainError, ErrorCode
from app.domain.ports import IntegrationError
from app.domain.protection_watch import ALERT_TARGET, LOG_DESTINATION, weakened
from app.domain.security_log import WAF_BURST
from app.domain.staff import StaffMember, StaffStatus
from tests.fakes.alerts import FakeAlertWriter
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeAlertSenders, FakeBotTokens
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import ORG_ADMIN, OUTSIDER, SUPER, two_organisations
from tests.support.domain import NOW

REPEAT = timedelta(hours=4)
STAYS = timedelta(hours=24)


PERIOD = timedelta(days=180)
compose = FakeAlertWriter()


def down(org: str | None = "demo", at: timedelta = timedelta()) -> AuditEvent:
    return AuditEvent(
        NOW + at,
        SYSTEM_ACTOR,
        HEALTH_EVENT,
        Outcome.FAILURE,
        "down",
        org,
        None,
        "platform:wxcc,from:ok,to:down",
        Source.SYSTEM,
    )


@pytest.fixture
def uow() -> InMemoryUnitOfWork:
    return InMemoryUnitOfWork(two_organisations())


def target(
    org_id: int | None = 1, kind: AlertChannelKind = AlertChannelKind.EMAIL, level: str = "warning"
) -> AlertTarget:
    address = (
        "ops@voorbeeld.nl" if kind is AlertChannelKind.EMAIL else "Y2lzY29zcGFyazovL3VzL1JPT00v"
    )
    return AlertTarget(None, org_id, kind, address, level)


def test_a_target_needs_a_valid_address_and_level() -> None:
    with pytest.raises(DomainError):
        AlertTarget(None, 1, AlertChannelKind.EMAIL, "not an address", "warning")
    with pytest.raises(DomainError):
        AlertTarget(None, 1, AlertChannelKind.WEBEX_SPACE, "short", "warning")
    with pytest.raises(DomainError):
        AlertTarget(None, 1, AlertChannelKind.EMAIL, "ops@voorbeeld.nl", "info")


def test_step_sends_a_new_streak_and_repeats_only_after_the_interval() -> None:
    alert = Alert(HEALTH_EVENT, AlertLevel.OUTAGE, "down", "demo", None, "", NOW, NOW)
    assert step(alert, None, NOW, REPEAT) is Action.SEND
    sent = DeliveryState(1, alert.key, alert.token, NOW)
    assert step(alert, sent, NOW + timedelta(hours=1), REPEAT) is Action.WAIT
    assert step(alert, sent, NOW + REPEAT, REPEAT) is Action.SEND
    assert step(alert, DeliveryState(1, alert.key, "other", NOW), NOW, REPEAT) is Action.SEND


def test_a_failure_is_retried_then_waits_for_the_repeat() -> None:
    alert = Alert(HEALTH_EVENT, AlertLevel.OUTAGE, "down", "demo", None, "", NOW, NOW)
    state = DeliveryState(1, alert.key, alert.token)
    for wait in RETRY_AFTER:
        state = outcome(state, alert, False, NOW, REPEAT)
        assert state.retry_at == NOW + wait
        assert step(alert, state, NOW, REPEAT) is Action.WAIT
        assert step(alert, state, NOW + wait, REPEAT) is Action.SEND
    state = outcome(state, alert, False, NOW, REPEAT)
    assert step(alert, state, NOW + timedelta(hours=1), REPEAT) is Action.WAIT
    assert step(alert, state, NOW + REPEAT, REPEAT) is Action.SEND
    done = outcome(state, alert, True, NOW, REPEAT)
    assert (done.sent_at, done.attempts, done.retry_at) == (NOW, 0, None)


async def test_the_notifier_sends_once_counts_and_repeats(uow: InMemoryUnitOfWork) -> None:
    async with uow.locked() as tx:
        await tx.add_alert_target(target())
        await tx.add_alert_target(target(None))  # the platform's: not the organisation's alert
    uow.state.audit.append(down())
    senders, clock = FakeAlertSenders(), FixedClock(NOW)
    notifier = AlertNotifier(uow, clock, senders, compose, REPEAT, STAYS, 200, PERIOD)
    assert await notifier.run() == 1
    for minutes in (5, 6, 7):  # three more reports while the alert lasts
        uow.state.audit.append(down(at=timedelta(minutes=minutes)))
    for _ in range(30):  # every minute a run: none sends, none counts on its own
        clock.advance(timedelta(minutes=1))
        assert not await notifier.run()
    assert await notifier.run() is None  # asked again within the minute: no run
    clock.advance(REPEAT)
    assert await notifier.run() == 1
    assert [address for address, _ in senders.sent] == ["ops@voorbeeld.nl"] * 2
    assert senders.sent[1][1].text.endswith("|demo|3|nl")  # the reports, not the runs


async def test_the_level_and_the_scope_decide_who_gets_an_alert(uow: InMemoryUnitOfWork) -> None:
    async with uow.locked() as tx:
        await tx.add_alert_target(target(1, level="outage"))
        await tx.add_alert_target(target(2))
    degraded = AuditEvent(
        NOW,
        SYSTEM_ACTOR,
        HEALTH_EVENT,
        Outcome.FAILURE,
        "degraded",
        "demo",
        None,
        "platform:wxcc",
        Source.SYSTEM,
    )
    uow.state.audit.append(degraded)
    senders = FakeAlertSenders()
    assert (
        await AlertNotifier(
            uow, FixedClock(NOW), senders, compose, REPEAT, STAYS, 200, PERIOD
        ).run()
        == 0
    )


async def test_a_failed_delivery_is_an_event_and_never_an_alert(uow: InMemoryUnitOfWork) -> None:
    async with uow.locked() as tx:
        await tx.add_alert_target(target())
    uow.state.audit.append(down())
    senders = FakeAlertSenders()
    senders.error = IntegrationError("unreachable", retryable=True)
    clock = FixedClock(NOW)
    notifier = AlertNotifier(uow, clock, senders, compose, REPEAT, STAYS, 200, PERIOD)
    assert await notifier.run() == 0
    (failed,) = [e for e in uow.state.audit if e.action == DELIVERY_FAILED]
    assert (failed.reason, failed.organisation) == ("unreachable", "demo")
    assert "ops@" not in failed.detail
    senders.error = None
    clock.advance(RETRY_AFTER[0] - timedelta(seconds=1))
    assert await notifier.run() is None  # within the minute: no run, the retry waits
    clock.advance(timedelta(seconds=1))
    assert await notifier.run() == 1  # the first retry, a minute after the failure


EMAIL = ("email", "ops@voorbeeld.nl", "warning")


def make_service(
    uow: InMemoryUnitOfWork,
    senders: FakeAlertSenders | None = None,
    bots: FakeBotTokens | None = None,
) -> AlertTargetService:
    clock = FixedClock(NOW)
    return AlertTargetService(
        uow, clock, AdminService(uow, clock), senders or FakeAlertSenders(), compose, PERIOD, bots
    )


async def test_targets_are_managed_audited_and_tested(uow: InMemoryUnitOfWork) -> None:
    senders, bots = FakeAlertSenders(), FakeBotTokens()
    service = make_service(uow, senders, bots)
    target_id = await service.add(SUPER, "demo", *EMAIL)
    assert [t.id for t in await service.targets(SUPER, "demo")] == [target_id]
    assert await service.send_test(SUPER, "demo", target_id) is None
    assert senders.sent[0][1].subject == "question"
    senders.missing = {AlertChannelKind.EMAIL}
    assert await service.send_test(SUPER, "demo", target_id) == "no_sender"
    await service.set_bot(SUPER, "demo", "a" * 40)
    assert await service.has_bot(SUPER, "demo")
    with pytest.raises(DomainError):
        await service.set_bot(SUPER, "demo", "bad token with spaces")
    await service.remove(SUPER, "demo", target_id)
    details = [e.detail for e in uow.state.audit if e.outcome is audit.Outcome.SUCCESS]
    assert details[0] == f"alert_target.add,id:{target_id},kind:email"
    assert "alert_bot.set" in details
    assert not any("ops@" in d or "aaaa" in d for d in details)


async def test_only_who_may_manage_the_scope_changes_its_targets(uow: InMemoryUnitOfWork) -> None:
    service = make_service(uow)
    # integrations.manage is the superuser's alone (ADR 0039), so an organisation admin is
    # refused on both scopes, as is another organisation's admin.
    for principal, organisation in ((OUTSIDER, "demo"), (ORG_ADMIN, "demo"), (ORG_ADMIN, None)):
        with pytest.raises(DomainError) as caught:
            await service.add(principal, organisation, *EMAIL)
        assert caught.value.code is ErrorCode.NOT_PERMITTED
    await service.add(SUPER, None, *EMAIL)
    assert await service.has_bot(SUPER, None) is None  # no settings key: no bot can be kept


async def test_a_scope_has_at_most_ten_targets(uow: InMemoryUnitOfWork) -> None:
    service = make_service(uow)
    for number in range(MAX_TARGETS):
        await service.add(SUPER, "demo", "email", f"ops{number}@acme.example", "warning")
    with pytest.raises(DomainError) as caught:
        await service.add(SUPER, "demo", *EMAIL)
    assert caught.value.field == "targets"


async def test_a_target_is_known_by_its_kind_and_address_within_its_scope(
    uow: InMemoryUnitOfWork,
) -> None:
    service = make_service(uow)
    await service.add(SUPER, "demo", *EMAIL)

    with pytest.raises(DomainError) as caught:
        await service.add(SUPER, "demo", EMAIL[0], EMAIL[1], "outage")

    assert caught.value.code is ErrorCode.ALERT_TARGET_TAKEN
    assert caught.value.field == "address"
    with pytest.raises(DomainError):  # capitals make no other mailbox
        await service.add(SUPER, "demo", EMAIL[0], EMAIL[1].upper(), EMAIL[2])
    await service.add(SUPER, None, *EMAIL)  # the platform's list is another scope


def signal(
    org: str | None = "demo", at: timedelta = timedelta(), action: str = REVEALS_ALERT.action
) -> AuditEvent:
    outcome = Outcome.DENIED if action == WAF_BURST else Outcome.FAILURE
    return AuditEvent(
        NOW + at, SYSTEM_ACTOR, action, outcome, "too_many", org, None, "", Source.SYSTEM
    )


async def notifier_for(
    uow: InMemoryUnitOfWork,
    *targets: AlertTarget,
    repeat: timedelta = REPEAT,
    stays: timedelta = STAYS,
) -> tuple[AlertNotifier, FakeAlertSenders, FixedClock]:
    async with uow.locked() as tx:
        for one in targets:
            await tx.add_alert_target(one)
    senders, clock = FakeAlertSenders(), FixedClock(NOW)
    return AlertNotifier(uow, clock, senders, compose, repeat, stays, 200, PERIOD), senders, clock


async def test_a_signal_is_sent_again_only_when_it_happened_again(uow: InMemoryUnitOfWork) -> None:
    notifier, senders, clock = await notifier_for(uow, target())
    uow.state.audit.append(signal())
    assert await notifier.run() == 1
    clock.advance(REPEAT)
    assert await notifier.run() == 0  # still open, but nothing new to tell
    uow.state.audit.append(signal(at=REPEAT + timedelta(minutes=1)))
    clock.advance(timedelta(minutes=1))
    assert await notifier.run() == 1
    uow.state.audit.append(signal(at=REPEAT + timedelta(minutes=2)))
    clock.advance(timedelta(minutes=1))
    assert await notifier.run() == 0  # again within the repeat interval: counted, sent later
    clock.advance(REPEAT)
    assert await notifier.run() == 1
    assert senders.sent[-1][1].text.endswith("|demo|1|nl")


async def test_a_signal_held_back_outlives_a_repeat_longer_than_it_stays_open(
    uow: InMemoryUnitOfWork,
) -> None:
    week = timedelta(hours=168)
    notifier, _, clock = await notifier_for(
        uow, target(None), repeat=week, stays=timedelta(hours=1)
    )
    uow.state.audit.append(signal(None, action=WAF_BURST))
    assert await notifier.run() == 1
    uow.state.audit.append(signal(None, timedelta(minutes=5), WAF_BURST))
    clock.advance(week)
    assert await notifier.run() == 1


async def test_a_flood_of_signals_sends_one_message_per_repeat(uow: InMemoryUnitOfWork) -> None:
    notifier, senders, clock = await notifier_for(uow, target(None))
    for second in range(1, 1801):  # more than the events that are read: the start is lost
        uow.state.audit.append(signal(None, timedelta(seconds=second), WAF_BURST))
        clock.advance(timedelta(seconds=1))
        await notifier.run()
    assert len(senders.sent) == 1


async def test_a_signal_without_a_target_of_its_own_goes_to_the_platform(
    uow: InMemoryUnitOfWork,
) -> None:
    notifier, senders, _ = await notifier_for(uow, target(None), target(1, level="outage"))
    uow.state.audit += [signal(), down()]
    assert await notifier.run() == 2
    # The organisation asked for outages only, so nobody there gets the signal: the platform
    # does. The lasting alert (an outage) keeps to its own scope.
    assert {(m.subject, m.text.split("|")[2]) for _, m in senders.sent} == {
        (REVEALS_ALERT.action, "demo"),
        (HEALTH_EVENT, "demo"),
    }


async def test_a_wave_of_bookings_nobody_there_takes_goes_to_the_platform(
    uow: InMemoryUnitOfWork,
) -> None:
    """ADR 0160: a lasting condition, but nobody hearing of an attack is no option."""
    wave = AuditEvent(
        NOW,
        SYSTEM_ACTOR,
        BOOKING_WAVE_EVENT,
        Outcome.FAILURE,
        BOOKING_WAVE_REASON,
        "demo",
        "demo",
        "count:90,usual:10",
        Source.SYSTEM,
    )
    uow.state.audit.append(wave)
    notifier, senders, _ = await notifier_for(uow, target(None))
    assert await notifier.run() == 1
    assert [m.subject for _, m in senders.sent] == [BOOKING_WAVE_EVENT]


async def test_a_signal_an_organisation_takes_itself_stays_there(uow: InMemoryUnitOfWork) -> None:
    notifier, _, _ = await notifier_for(uow, target(None), target(1))
    uow.state.audit.append(signal())
    assert await notifier.run() == 1


async def test_a_failed_signal_is_retried(uow: InMemoryUnitOfWork) -> None:
    notifier, senders, clock = await notifier_for(uow, target())
    uow.state.audit.append(signal())
    senders.error = IntegrationError("unreachable", retryable=True)
    assert await notifier.run() == 0
    senders.error = None
    clock.advance(RETRY_AFTER[0])
    assert await notifier.run() == 1


async def test_a_signal_that_the_own_targets_cannot_deliver_goes_to_the_platform(
    uow: InMemoryUnitOfWork,
) -> None:
    space = target(1, AlertChannelKind.WEBEX_SPACE)
    notifier, senders, clock = await notifier_for(uow, target(None), space)
    senders.missing = {AlertChannelKind.WEBEX_SPACE}  # its bot token was removed
    uow.state.audit += [signal(), down()]
    for _ in range(30):
        await notifier.run()
        clock.advance(timedelta(minutes=1))
    # The first try and the three retries (after 1, 5 and 15 minutes) come first; the lasting
    # alert stays in its own scope.
    assert [m.subject for _, m in senders.sent] == [REVEALS_ALERT.action]


async def test_a_new_target_gets_no_signal_that_has_closed(uow: InMemoryUnitOfWork) -> None:
    notifier, senders, clock = await notifier_for(uow, target(), stays=timedelta(hours=1))
    uow.state.audit.append(signal())
    assert await notifier.run() == 1
    async with uow.locked() as tx:
        await tx.add_alert_target(target(1, AlertChannelKind.WEBEX_SPACE))
    clock.advance(timedelta(hours=1))
    assert await notifier.run() == 0
    assert len(senders.sent) == 1


async def test_a_signal_stored_late_is_still_sent(uow: InMemoryUnitOfWork) -> None:
    notifier, _, clock = await notifier_for(uow, target())
    uow.state.audit.append(signal(at=-timedelta(seconds=2)))
    assert await notifier.run() == 1
    # Stamped before that run, but its transaction committed after the run had read the log.
    uow.state.audit.append(signal(at=-timedelta(seconds=1)))
    clock.advance(REPEAT)
    assert await notifier.run() == 1


def test_a_target_of_an_unknown_organisation_gets_nothing() -> None:
    alert = Alert(WAF_BURST, AlertLevel.WARNING, "", None, None, "", NOW, NOW, signal=True)
    assert recipients(alert, [target(99)], {None: None, 1: "demo"}, set()) == []


async def test_a_held_signal_reaches_the_platform_after_it_closed_when_the_own_target_broke(
    uow: InMemoryUnitOfWork,
) -> None:
    space = target(1, AlertChannelKind.WEBEX_SPACE)
    notifier, senders, clock = await notifier_for(
        uow, target(None), space, stays=timedelta(hours=1)
    )
    uow.state.audit.append(signal())
    assert await notifier.run() == 1
    uow.state.audit.append(signal(at=timedelta(minutes=30)))  # held back by the repeat
    senders.missing = {AlertChannelKind.WEBEX_SPACE}
    clock.advance(REPEAT)
    for _ in range(25):
        await notifier.run()
        clock.advance(timedelta(minutes=1))
    assert [address for address, _ in senders.sent] == [space.address, "ops@voorbeeld.nl"]


@pytest.mark.parametrize("level", ["warning", "outage"])
async def test_a_removed_target_is_told_and_so_are_the_others(
    uow: InMemoryUnitOfWork, level: str
) -> None:
    senders = FakeAlertSenders()
    service = make_service(uow, senders)
    first = await service.add(SUPER, None, "email", "first@voorbeeld.nl", "warning")
    await service.add(SUPER, None, "email", "second@voorbeeld.nl", level)

    await service.remove(SUPER, None, first)
    told = [(address, message.subject) for address, message in senders.sent]
    assert told == [("first@voorbeeld.nl", LAST_ALERT)]  # before anyone else looks

    notifier = AlertNotifier(uow, FixedClock(NOW), senders, compose, REPEAT, STAYS, 200, PERIOD)
    assert await notifier.run() == 1
    assert senders.sent[-1][0] == "second@voorbeeld.nl"


async def test_removing_the_last_target_cannot_be_done_in_silence(uow: InMemoryUnitOfWork) -> None:
    senders = FakeAlertSenders()
    service = make_service(uow, senders)
    for name in ("first", "second"):
        await service.add(SUPER, None, "email", f"{name}@voorbeeld.nl", "outage")
    for stored in await service.targets(SUPER, None):
        await service.remove(SUPER, None, stored.id or 0)

    assert [address for address, _ in senders.sent] == ["first@voorbeeld.nl", "second@voorbeeld.nl"]


async def test_a_removal_goes_through_when_its_message_fails(uow: InMemoryUnitOfWork) -> None:
    senders = FakeAlertSenders()
    service = make_service(uow, senders)
    target_id = await service.add(SUPER, "demo", *EMAIL)
    senders.error = IntegrationError("smtp", retryable=True)

    await service.remove(SUPER, "demo", target_id)

    assert await service.targets(SUPER, "demo") == []
    actions = [e.action for e in uow.state.audit]
    assert actions.count("protection.weakened") == actions.count(DELIVERY_FAILED) == 1
    assert "ops@" not in repr(uow.state.audit)


async def test_the_last_message_of_a_replaced_bot_warns_its_spaces(
    uow: InMemoryUnitOfWork,
) -> None:
    bots = FakeBotTokens()
    senders = FakeAlertSenders(bots)
    service = make_service(uow, senders, bots)
    space = target(kind=AlertChannelKind.WEBEX_SPACE).address
    await service.add(SUPER, "demo", "webex_space", space, "warning")
    await service.add(SUPER, "demo", *EMAIL)
    await service.set_bot(SUPER, "demo", "a" * 40)
    assert senders.sent == []  # the first bot takes nothing away

    await service.set_bot(SUPER, "demo", None)

    assert [address for address, _ in senders.sent] == [space]
    assert senders.tokens == ["a" * 40]  # the old bot was still there to post it
    signals = [
        e.detail.partition(",at:")[0] for e in uow.state.audit if e.action == "protection.weakened"
    ]
    assert signals == ["what:alert_bot.removed"]


async def test_a_harmless_change_never_holds_back_the_message_about_the_next(
    uow: InMemoryUnitOfWork,
) -> None:
    async with uow.locked() as tx:
        await tx.add_alert_target(target(None))
    senders, clock = FakeAlertSenders(), FixedClock(NOW)
    notifier = AlertNotifier(uow, clock, senders, compose, REPEAT, STAYS, 200, PERIOD)
    for _ in range(2):  # a new token first, and the real change to the same destination after it
        clock.advance(timedelta(minutes=2))
        what = "log_destination.3.changed"
        uow.state.audit.append(weakened(clock.now(), "sub-super", LOG_DESTINATION, what))
        assert await notifier.run() == 1

    assert len(senders.sent) == 2


async def test_many_changes_elsewhere_never_push_a_signal_out_of_sight(
    uow: InMemoryUnitOfWork,
) -> None:
    async with uow.locked() as tx:
        await tx.add_alert_target(target(None))
    first = weakened(NOW, "sub-super", LOG_DESTINATION, "log_destination.3.deleted")
    uow.state.audit.append(first)
    for turn in range(300):
        uow.state.audit.append(weakened(NOW, "sub-org", ALERT_TARGET, "x", "demo", turn))
    senders = FakeAlertSenders()
    notifier = AlertNotifier(uow, FixedClock(NOW), senders, compose, REPEAT, STAYS, 200, PERIOD)
    await notifier.run()

    assert any("|log_destination_weakened|None|" in message.text for _, message in senders.sent)


async def test_a_sender_that_cannot_be_made_is_recorded_and_stops_nothing(
    uow: InMemoryUnitOfWork,
) -> None:
    senders = FakeAlertSenders()
    service = make_service(uow, senders)
    target_id = await service.add(SUPER, "demo", *EMAIL)
    senders.unreadable = True

    await service.remove(SUPER, "demo", target_id)

    failed = [e.reason for e in uow.state.audit if e.action == DELIVERY_FAILED]
    assert failed == ["secret_unreadable"]


async def _logged_in(
    uow: InMemoryUnitOfWork, name: str, days: int, email: str | None, role: Role = Role.SUPERUSER
) -> None:
    at = NOW + timedelta(days=days)
    async with uow.locked() as tx:
        await tx.save_staff(
            StaffMember(name, name, frozenset({role}), frozenset(), at, at, at, email=email)
        )


async def test_the_first_superuser_is_proposed_until_that_address_is_a_target(
    uow: InMemoryUnitOfWork,
) -> None:
    service = make_service(uow)
    assert await service.proposal(SUPER) is None
    await _logged_in(uow, "later", 5, "later@voorbeeld.nl")
    await _logged_in(uow, "first", 1, "First@voorbeeld.nl")
    await _logged_in(uow, "nameless", 0, None)
    await _logged_in(uow, "org", 0, "org@voorbeeld.nl", Role.ORG_ADMIN)
    assert await service.proposal(SUPER) == "First@voorbeeld.nl"
    await service.add(SUPER, None, "email", "first@voorbeeld.nl", "warning")
    assert await service.proposal(SUPER) is None


async def test_an_address_that_takes_no_alerts_is_not_proposed(uow: InMemoryUnitOfWork) -> None:
    await _logged_in(uow, "first", 1, "admin@localhost")
    assert await make_service(uow).proposal(SUPER) is None


async def test_a_suspended_superuser_is_not_proposed(uow: InMemoryUnitOfWork) -> None:
    await _logged_in(uow, "gone", 0, "gone@voorbeeld.nl")
    async with uow.locked() as tx:
        await tx.set_staff_status("gone", StaffStatus.SUSPENDED, NOW)
    assert await make_service(uow).proposal(SUPER) is None


async def test_only_the_platforms_administrator_sees_the_proposal(uow: InMemoryUnitOfWork) -> None:
    with pytest.raises(DomainError) as caught:
        await make_service(uow).proposal(ORG_ADMIN)
    assert caught.value.code is ErrorCode.NOT_PERMITTED


async def test_the_worker_asks_a_recipient_again_when_its_period_ends(
    uow: InMemoryUnitOfWork,
) -> None:
    notifier, senders, clock = await notifier_for(uow, replace(target(None), confirmed_at=NOW))
    assert await notifier.run() == 0
    clock.advance(PERIOD)
    assert await notifier.run() == 1
    assert senders.sent[0][1].subject == "question"
    clock.advance(timedelta(minutes=1))
    assert await notifier.run() == 0
