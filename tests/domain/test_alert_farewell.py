"""Moving the mail server that alerts travel by is never silent (ADR 0162)."""

from dataclasses import replace

import pytest

from app.domain.admin import AdminService
from app.domain.alert_farewell import Farewell
from app.domain.alert_model import AlertChannelKind, AlertTarget, RenderedAlert
from app.domain.alerts import Alert
from app.domain.channel_service import ChannelSettingsService
from app.domain.channel_settings import SmtpSecurity, SmtpSettings
from app.domain.channels import ChannelKind
from app.domain.errors import DomainError
from app.domain.settings_registry import BY_KEY
from app.domain.settings_service import SettingsService
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeAlertSender, FakeAlertSenders
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.admin import SUPER, two_organisations
from tests.support.domain import NOW

PLATFORM, DEMO = "platform@voorbeeld.nl", "demo@voorbeeld.nl"
ELSEWHERE = SmtpSettings(
    "mail.elsewhere.example", 587, SmtpSecurity.STARTTLS, None, "plan@voorbeeld.nl"
)


def compose(alert: Alert, target: AlertTarget, reports: int, locale: str) -> RenderedAlert:
    return RenderedAlert(alert.action, alert.reason, "")


class Env:
    """The two services that move a mail server, and what their targets were told."""

    def __init__(self) -> None:
        self.uow = InMemoryUnitOfWork(two_organisations())
        self.senders = FakeAlertSenders()
        clock = FixedClock(NOW)
        admin = AdminService(self.uow, clock)
        farewell = Farewell(self.uow, clock, self.senders, compose)
        self.channels = ChannelSettingsService(self.uow, clock, admin, farewell=lambda: farewell)
        self.settings = SettingsService(
            self.uow,
            clock,
            admin,
            locked=lambda: (),
            combination=lambda _: None,
            farewell=lambda: farewell,
        )

    @property
    def told(self) -> list[str]:
        return [address for address, _ in self.senders.sent]

    @property
    def signals(self) -> list[tuple[str, str | None]]:
        return [
            (e.reason, e.organisation)
            for e in self.uow.state.audit
            if e.action == "protection.weakened"
        ]


@pytest.fixture
async def env() -> Env:
    env = Env()
    async with env.uow.locked() as tx:
        for owner, address in ((None, PLATFORM), (1, DEMO)):
            await tx.add_alert_target(AlertTarget(None, owner, AlertChannelKind.EMAIL, address))
    return env


async def test_an_organisations_mail_server_that_moves_or_goes_is_told(env: Env) -> None:
    await env.channels.save(SUPER, "demo", ELSEWHERE, None)
    assert env.told == [DEMO]
    await env.channels.save(SUPER, "demo", ELSEWHERE, None)  # nothing changed
    assert env.told == [DEMO]
    await env.channels.remove(SUPER, "demo", ChannelKind.EMAIL)

    assert env.told == [DEMO, DEMO]
    assert env.signals == [("alert_mail_changed", "demo")] * 2


async def test_the_platforms_mail_server_tells_who_travels_by_it(env: Env) -> None:
    await env.settings.change(SUPER, "smtp_host", "mail.elsewhere.example")
    assert env.told == [PLATFORM, DEMO]
    await env.channels.save(SUPER, "demo", ELSEWHERE, None)  # from here on by its own
    env.senders.sent.clear()

    assert await env.settings.reset(SUPER, "smtp_host")

    assert env.told == [PLATFORM]
    assert env.signals.count(("alert_mail_changed", None)) == 2


async def test_a_confirmation_ends_with_the_route_it_came_by(env: Env) -> None:
    async with env.uow.locked() as tx:
        (stored,) = [t for t in await tx.alert_targets_of(None) if t.kind is AlertChannelKind.EMAIL]
        await tx.save_alert_question(
            replace(stored, confirmed_at=NOW, asked_at=NOW, question_hash="f" * 64)
        )

    await env.settings.change(SUPER, "smtp_port", "2525")

    async with env.uow.read() as tx:
        (now,) = [t for t in await tx.alert_targets_of(None) if t.id == stored.id]
    assert (now.confirmed_at, now.asked_at, now.question_hash) == (None, None, None)


async def test_a_question_asked_while_the_last_message_travels_stays(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with env.uow.locked() as tx:
        (stored,) = await tx.alert_targets_of(None)
    asked = replace(stored, asked_at=NOW, question_hash="e" * 64)
    send = FakeAlertSender.send

    async def slowly(self: FakeAlertSender, address: str, alert: RenderedAlert) -> None:
        await send(self, address, alert)
        async with env.uow.locked() as tx:
            await tx.save_alert_question(asked)

    monkeypatch.setattr(FakeAlertSender, "send", slowly)
    await env.settings.change(SUPER, "smtp_port", "2525")

    async with env.uow.read() as tx:
        assert await tx.alert_targets_of(None) == [asked]


async def test_a_reset_to_the_same_value_tells_nobody(env: Env) -> None:
    async with env.uow.locked() as tx:
        await tx.save_platform_setting("smtp_port", BY_KEY["smtp_port"].default, NOW, None)

    assert await env.settings.reset(SUPER, "smtp_port")

    assert env.told == []
    assert env.signals == []


async def test_another_setting_or_a_refused_change_tells_nobody(env: Env) -> None:
    await env.settings.change(SUPER, "planner_changes_alert_per_hour", "9")
    await env.settings.change(SUPER, "mail_domain_recheck_hours", "48")
    with pytest.raises(DomainError):
        await env.settings.change(SUPER, "smtp_port", "no number")

    assert env.told == []
    assert env.signals == []


async def test_a_mail_server_without_alerts_raises_nothing() -> None:
    env = Env()
    await env.channels.save(SUPER, "demo", ELSEWHERE, None)
    await env.settings.change(SUPER, "smtp_host", "mail.elsewhere.example")

    assert env.signals == []


async def test_one_form_with_more_fields_sends_one_message_even_when_a_field_is_refused(
    env: Env,
) -> None:
    form = [
        ("smtp_host", "mail.elsewhere.example", None),
        ("mail_from", "plan@voorbeeld.nl", None),
        ("smtp_port", "no number", None),
        ("smtp_username", "never reached", None),
    ]
    with pytest.raises(DomainError) as refused:
        await env.settings.change_all(SUPER, form)

    assert refused.value.field == "smtp_port"
    assert env.told == [PLATFORM, DEMO]
    assert env.signals == [("alert_mail_changed", None)] * 2


async def test_a_dead_mail_server_never_keeps_the_admin_waiting(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.domain.alert_farewell.PATIENCE", 0.01)
    env.senders.hangs = True

    await env.channels.save(SUPER, "demo", ELSEWHERE, None)

    failed = [e.reason for e in env.uow.state.audit if e.action == "alert.delivery_failed"]
    assert failed == ["timeout"]
