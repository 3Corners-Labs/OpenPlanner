"""The worker's periodic check of the sender domains (ADR 0073 decision 6, step 2)."""

from datetime import timedelta

import pytest

from app.domain.audit import Outcome
from app.domain.channel_settings import ChannelSettings, SmtpSecurity, SmtpSettings
from app.domain.channels import ChannelKind
from app.domain.mail_domain import MailDomainCheck, Verdict
from app.domain.mail_domain_watch import EVENT, MailDomainWatch, is_worse
from app.domain.scheduling import Organisation
from app.domain.system_log import SystemLog
from tests.fakes.clock import FixedClock
from tests.fakes.dns import FakeTxtResolver
from tests.fakes.persistence import InMemoryUnitOfWork, State
from tests.support.domain import NOW

INTERVAL = timedelta(hours=24)
SPF = "v=spf1 include:_spf.relay.example -all"
DMARC = "_dmarc.demo.nl"
DKIM = "s1._domainkey.demo.nl"
HEALTHY = {
    "demo.nl": (SPF,),
    DMARC: ("v=DMARC1; p=reject",),
    DKIM: ("v=DKIM1; k=rsa; p=MIGfMA0GCSq",),
}


def smtp(address: str = "afspraak@demo.nl", selector: str | None = "s1") -> ChannelSettings:
    config = SmtpSettings(
        "smtp.demo.nl",
        587,
        SmtpSecurity.STARTTLS,
        "afspraak",
        address,
        dkim_selector=selector,
    )
    return ChannelSettings(config, True, NOW)


def unit(*configs: ChannelSettings | None) -> InMemoryUnitOfWork:
    """One organisation per entry; ``None`` is an organisation without its own mail server."""
    state = State()
    for number, settings in enumerate(configs, start=1):
        state.organisations[number] = Organisation(number, f"Org {number}", f"org-{number}")
        state.organisation_slugs[number] = f"org-{number}"
        if settings is not None:
            state.channel_settings[(number, ChannelKind.EMAIL)] = settings
    return InMemoryUnitOfWork(state)


def watch(
    uow: InMemoryUnitOfWork,
    clock: FixedClock,
    dns: FakeTxtResolver,
    fallback: str | None = None,
) -> MailDomainWatch:
    return MailDomainWatch(
        uow, clock, dns, SystemLog(uow, clock), lambda: INTERVAL, lambda: fallback
    )


def events(uow: InMemoryUnitOfWork) -> list[tuple[str, Outcome, str, str]]:
    return [(e.action, e.outcome, e.reason, e.detail) for e in uow.state.audit]


def stored(
    uow: InMemoryUnitOfWork, domain: str = "demo.nl", selector: str = "s1"
) -> MailDomainCheck:
    return uow.state.mail_domain_checks[(domain, selector)]


async def test_the_first_look_is_a_baseline_and_raises_no_event(clock: FixedClock) -> None:
    """What the superuser already saw on demand is not news; a warning is stored as is."""
    uow = unit(smtp())
    dns = FakeTxtResolver({**HEALTHY, DMARC: ("v=DMARC1; p=none",)})

    checked = await watch(uow, clock, dns).run()

    assert [c.finding for c in checked] == [Verdict.WARNING]
    assert stored(uow).dmarc is Verdict.WARNING
    assert stored(uow).checked_at == NOW
    assert events(uow) == []


async def test_a_domain_is_looked_up_only_when_due(clock: FixedClock) -> None:
    uow = unit(smtp())
    dns = FakeTxtResolver(dict(HEALTHY))

    await watch(uow, clock, dns).run()
    asked = len(dns.asked)
    clock.advance(INTERVAL - timedelta(minutes=1))
    assert await watch(uow, clock, dns).run() == []
    assert len(dns.asked) == asked
    clock.advance(timedelta(minutes=1))
    await watch(uow, clock, dns).run()

    assert len(dns.asked) == 2 * asked
    assert stored(uow).checked_at == NOW + INTERVAL


async def test_a_record_that_gets_worse_is_a_system_event(clock: FixedClock) -> None:
    uow = unit(smtp())
    dns = FakeTxtResolver(dict(HEALTHY))
    await watch(uow, clock, dns).run()
    dns.records[DMARC] = ()
    clock.advance(INTERVAL)

    await watch(uow, clock, dns).run()

    assert stored(uow).dmarc is Verdict.MISSING
    assert events(uow) == [(EVENT, Outcome.FAILURE, "missing", "domain:demo.nl,record:dmarc")]


async def test_each_worsened_record_has_its_own_event(clock: FixedClock) -> None:
    uow = unit(smtp())
    dns = FakeTxtResolver(dict(HEALTHY))
    await watch(uow, clock, dns).run()
    dns.records["demo.nl"] = (SPF, "v=spf1 -all")
    dns.records[DKIM] = ("v=DKIM1; p=",)
    clock.advance(INTERVAL)

    await watch(uow, clock, dns).run()

    assert events(uow) == [
        (EVENT, Outcome.FAILURE, "invalid", "domain:demo.nl,record:spf"),
        (EVENT, Outcome.FAILURE, "invalid", "domain:demo.nl,record:dkim"),
    ]


async def test_a_lasting_problem_is_reported_once(clock: FixedClock) -> None:
    uow = unit(smtp())
    dns = FakeTxtResolver(dict(HEALTHY))
    await watch(uow, clock, dns).run()
    dns.records[DMARC] = ()
    for _ in range(3):
        clock.advance(INTERVAL)
        await watch(uow, clock, dns).run()

    assert len(events(uow)) == 1


async def test_a_milder_problem_that_gets_worse_is_reported(clock: FixedClock) -> None:
    uow = unit(smtp())
    dns = FakeTxtResolver({**HEALTHY, DMARC: ("v=DMARC1; p=none",)})
    await watch(uow, clock, dns).run()
    dns.records[DMARC] = ()
    clock.advance(INTERVAL)

    await watch(uow, clock, dns).run()

    assert events(uow) == [(EVENT, Outcome.FAILURE, "missing", "domain:demo.nl,record:dmarc")]


async def test_a_return_to_ok_is_recorded_once(clock: FixedClock) -> None:
    uow = unit(smtp())
    dns = FakeTxtResolver({**HEALTHY, DMARC: ()})
    await watch(uow, clock, dns).run()
    dns.records[DMARC] = ("v=DMARC1; p=quarantine",)
    clock.advance(INTERVAL)
    await watch(uow, clock, dns).run()
    clock.advance(INTERVAL)
    await watch(uow, clock, dns).run()

    assert events(uow) == [(EVENT, Outcome.SUCCESS, "ok", "domain:demo.nl")]


async def test_an_outage_of_the_resolver_changes_no_verdict_and_raises_nothing(
    clock: FixedClock,
) -> None:
    """A failed lookup is *unknown*, never a worsening: the stored verdicts stay."""
    uow = unit(smtp())
    dns = FakeTxtResolver(dict(HEALTHY))
    await watch(uow, clock, dns).run()
    down = FakeTxtResolver({"demo.nl": None, DMARC: None, DKIM: None})
    clock.advance(INTERVAL)

    await watch(uow, clock, down).run()

    assert (stored(uow).spf, stored(uow).dkim, stored(uow).dmarc) == (Verdict.OK,) * 3
    assert stored(uow).checked_at == NOW + INTERVAL
    assert events(uow) == []


async def test_an_outage_at_the_first_look_stores_unknown_without_an_event(
    clock: FixedClock,
) -> None:
    uow = unit(smtp())

    await watch(uow, clock, FakeTxtResolver({"demo.nl": None, DMARC: None, DKIM: None})).run()

    assert stored(uow).finding is Verdict.UNKNOWN
    assert events(uow) == []


async def test_removing_the_selector_is_not_a_worsening(clock: FixedClock) -> None:
    uow = unit(smtp(selector="s1"))
    dns = FakeTxtResolver(dict(HEALTHY))
    await watch(uow, clock, dns).run()
    uow.state.channel_settings[(1, ChannelKind.EMAIL)] = smtp(selector=None)
    clock.advance(INTERVAL)

    await watch(uow, clock, dns).run()

    assert stored(uow, selector="").dkim is Verdict.NOT_CHECKED
    assert events(uow) == []


async def test_a_changed_selector_starts_from_a_new_baseline_and_forgets_the_old_one(
    clock: FixedClock,
) -> None:
    uow = unit(smtp(selector="s1"))
    dns = FakeTxtResolver(dict(HEALTHY))
    await watch(uow, clock, dns).run()
    uow.state.channel_settings[(1, ChannelKind.EMAIL)] = smtp(selector="s2")

    await watch(uow, clock, dns).run()

    assert set(uow.state.mail_domain_checks) == {("demo.nl", "s2")}
    assert events(uow) == []


async def test_a_domain_shared_by_two_organisations_is_checked_once(clock: FixedClock) -> None:
    uow = unit(smtp(), smtp("info@DEMO.nl"))
    dns = FakeTxtResolver(dict(HEALTHY))

    await watch(uow, clock, dns).run()

    assert dns.asked.count("demo.nl") == 1
    assert len(uow.state.mail_domain_checks) == 1


async def test_the_fallback_sender_is_checked_for_organisations_without_their_own(
    clock: FixedClock,
) -> None:
    uow = unit(None)
    dns = FakeTxtResolver({"relay.example": (SPF,)})

    await watch(uow, clock, dns, fallback="Afspraken <noreply@relay.example>").run()

    assert set(uow.state.mail_domain_checks) == {("relay.example", "")}
    assert "s1._domainkey.relay.example" not in dns.asked


async def test_nothing_is_looked_up_without_a_sender(clock: FixedClock) -> None:
    uow = unit(None)
    dns = FakeTxtResolver(dict(HEALTHY))

    assert await watch(uow, clock, dns).run() == []

    assert dns.asked == []
    assert uow.state.mail_domain_checks == {}


async def test_a_sender_that_is_no_longer_in_use_is_forgotten(clock: FixedClock) -> None:
    uow = unit(smtp())
    dns = FakeTxtResolver(dict(HEALTHY))
    await watch(uow, clock, dns).run()
    del uow.state.channel_settings[(1, ChannelKind.EMAIL)]

    await watch(uow, clock, dns).run()

    assert uow.state.mail_domain_checks == {}


async def test_the_event_carries_the_domain_and_codes_only(clock: FixedClock) -> None:
    """The system log never holds a record text, an address or a name of a person."""
    uow = unit(smtp("jan.jansen@demo.nl"))
    dns = FakeTxtResolver(dict(HEALTHY))
    await watch(uow, clock, dns).run()
    dns.records[DMARC] = ("v=DMARC1; secret-token",)
    clock.advance(INTERVAL)

    await watch(uow, clock, dns).run()

    text = repr(events(uow))
    assert "jan" not in text
    assert "secret-token" not in text


@pytest.mark.parametrize(
    ("old", "new", "worse"),
    [
        (Verdict.OK, Verdict.WARNING, True),
        (Verdict.WARNING, Verdict.MISSING, True),
        (Verdict.MISSING, Verdict.INVALID, True),
        (Verdict.OK, Verdict.NOT_CHECKED, False),
        (Verdict.NOT_CHECKED, Verdict.OK, False),
        (Verdict.NOT_CHECKED, Verdict.MISSING, True),
        (Verdict.MISSING, Verdict.WARNING, False),
        (Verdict.OK, Verdict.OK, False),
        (Verdict.UNKNOWN, Verdict.MISSING, False),
        (Verdict.OK, Verdict.UNKNOWN, False),
    ],
)
def test_what_counts_as_worse(old: Verdict, new: Verdict, worse: bool) -> None:
    assert is_worse(old, new) is worse
