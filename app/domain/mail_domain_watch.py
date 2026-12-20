"""The worker's periodic check of the sender domains (ADR 0073 decision 6, step 2).

Every ``mail_domain_recheck_hours`` the worker looks up SPF, DKIM and DMARC of each sender
domain in use, the organisations' own SMTP senders and the installation's fallback sender, with
the same rules as the check on demand (``app.domain.mail_domain``).

    run ─► senders in use ─► due? ─► check_domain ─► merged with the stored ─► stored
                                                                         └─ worse? ─► system event

The first look at a sender is a baseline: it is stored and raises nothing, because the superuser
saw it on demand. After that a record whose verdict got worse is a system event
``mail.domain_check`` with outcome *failure* (reason: the new verdict; detail: the domain and
the record), and the return of a domain with a problem to a clean bill is one event with outcome
*success*. A lasting problem is not reported again. A failed lookup is *unknown* and changes no
stored verdict, so a resolver outage never raises an alarm; a sender that is no longer in use is
forgotten. The events carry the domain name and codes only, never a record text or an address.
"""

from collections.abc import Callable
from datetime import datetime, timedelta

from app.domain.audit import Outcome
from app.domain.authorization import Scope
from app.domain.channel_settings import SmtpSettings
from app.domain.mail_domain import (
    SEVERITY,
    DomainReport,
    MailDomainCheck,
    Verdict,
    check_domain,
    sender_target,
)
from app.domain.ports import Clock, MailDomainResolver, Transaction, UnitOfWork
from app.domain.system_log import SystemLog

EVENT = "mail.domain_check"
"""The system event of a sender domain whose verdict got worse, or which recovered."""

_PROBLEMS = frozenset({Verdict.WARNING, Verdict.MISSING, Verdict.INVALID})
_CLEAN = frozenset({Verdict.OK, Verdict.NOT_CHECKED})
_Target = tuple[str, str]
"""A sender domain and its DKIM selector (``""`` when none is set)."""


def is_worse(old: Verdict, new: Verdict) -> bool:
    """Return whether a record's verdict got worse from ``old`` to ``new``.

    A verdict that is *unknown* (nothing was verified) or *not checked* is never a worsening,
    and a stored *unknown* is no baseline to fall from; *not checked* counts as *ok* when it
    is the stored one.
    """
    if new in (Verdict.UNKNOWN, Verdict.NOT_CHECKED) or old is Verdict.UNKNOWN:
        return False
    old = Verdict.OK if old is Verdict.NOT_CHECKED else old
    return SEVERITY.index(new) > SEVERITY.index(old)


class MailDomainWatch:
    """Re-checks the sender domains in use when they are due.

    Args:
        uow: Reads the senders and stores the verdicts.
        clock: Current time.
        resolver: Looks up TXT records.
        system_log: Writes the events (global: only the superuser sees them).
        interval: Returns ``mail_domain_recheck_hours`` as a period (read at every run).
        fallback_sender: Returns the installation's fallback sender address, or ``None``.
    """

    def __init__(  # noqa: PLR0913
        self,
        uow: UnitOfWork,
        clock: Clock,
        resolver: MailDomainResolver,
        system_log: SystemLog,
        interval: Callable[[], timedelta],
        fallback_sender: Callable[[], str | None],
    ) -> None:
        """Store the collaborators; nothing has been looked up yet."""
        self._uow = uow
        self._clock = clock
        self._resolver = resolver
        self._system_log = system_log
        self._interval = interval
        self._fallback_sender = fallback_sender

    async def run(self) -> list[MailDomainCheck]:
        """Check every sender domain that is due; return the new verdicts of the ones checked."""
        targets = await self._targets()
        async with self._uow.read() as tx:
            stored = {(c.domain, c.selector): c for c in await tx.get_mail_domain_checks()}
        checked = []
        for target in targets:
            before = stored.get(target)
            if before is not None and self._clock.now() - before.checked_at < self._interval():
                continue
            domain, selector = target
            report = await check_domain(self._resolver, domain, selector or None)
            after = _merged(before, report, selector, self._clock.now())
            async with self._uow.locked() as tx:  # the verdicts and their event, or neither
                await tx.save_mail_domain_check(after)
                await self._report(tx, before, after)
            checked.append(after)
        stale = [key for key in stored if key not in targets]
        if stale:
            async with self._uow.locked() as tx:
                for domain, selector in stale:
                    await tx.delete_mail_domain_check(domain, selector)
        return checked

    async def _targets(self) -> list[_Target]:
        """Return the sender domains in use with their DKIM selectors, each once."""
        async with self._uow.read() as tx:
            organisations = await tx.list_organisations(Scope(everything=True))
            settings = [await tx.get_channel_settings(o.id) for o in organisations]
        found = [
            sender_target(stored.config.sender_address, stored.config.dkim_selector)
            for channels in settings
            for stored in channels
            if isinstance(stored.config, SmtpSettings)
        ]
        fallback = self._fallback_sender()
        if fallback:
            found.append(sender_target(fallback, None))
        return list(dict.fromkeys(target for target in found if target is not None))

    async def _report(
        self, tx: Transaction, before: MailDomainCheck | None, after: MailDomainCheck
    ) -> None:
        """Write one event per record that got worse, and one when the domain is clean again."""
        if before is None:
            return
        for (record, old), (_, new) in zip(before.verdicts, after.verdicts, strict=True):
            if is_worse(old, new):
                await self._system_log.record_in(
                    tx,
                    EVENT,
                    Outcome.FAILURE,
                    reason=new.value,
                    detail=f"domain:{after.domain},record:{record.value}",
                )
        if before.finding in _PROBLEMS and after.finding in _CLEAN:
            await self._system_log.record_in(
                tx,
                EVENT,
                Outcome.SUCCESS,
                reason=Verdict.OK.value,
                detail=f"domain:{after.domain}",
            )


def _merged(
    before: MailDomainCheck | None, report: DomainReport, selector: str, now: datetime
) -> MailDomainCheck:
    """Return the stored verdicts after ``report``; a failed lookup keeps the old verdict."""
    spf, dkim, dmarc = (check.verdict for check in report.checks)
    if before is not None:
        spf, dkim, dmarc = (
            old if new is Verdict.UNKNOWN else new
            for old, new in zip(
                (before.spf, before.dkim, before.dmarc), (spf, dkim, dmarc), strict=True
            )
        )
    return MailDomainCheck(report.domain, selector, now, spf, dkim, dmarc)
