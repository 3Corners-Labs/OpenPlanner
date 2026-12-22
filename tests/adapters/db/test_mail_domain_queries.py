"""Storage of the latest verdicts per sender domain (ADR 0073 step 2)."""

from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.uow import SqlUnitOfWork
from app.domain.mail_domain import MailDomainCheck, Verdict
from tests.support.domain import NOW


def check(selector: str = "s1", **update: object) -> MailDomainCheck:
    base = MailDomainCheck("demo.nl", selector, NOW, Verdict.OK, Verdict.OK, Verdict.WARNING)
    return MailDomainCheck(**{**base.__dict__, **update})  # type: ignore[arg-type]


async def test_a_check_is_stored_per_domain_and_selector_and_replaced(
    engine: AsyncEngine,
) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.save_mail_domain_check(check("s1"))
        await tx.save_mail_domain_check(check(""))
        await tx.save_mail_domain_check(
            check("s1", checked_at=NOW + timedelta(hours=1), dmarc=Verdict.MISSING)
        )

    async with uow.read() as tx:
        stored = {(c.domain, c.selector): c for c in await tx.get_mail_domain_checks()}

    assert set(stored) == {("demo.nl", "s1"), ("demo.nl", "")}
    assert stored[("demo.nl", "s1")].dmarc is Verdict.MISSING
    assert stored[("demo.nl", "s1")].checked_at == NOW + timedelta(hours=1)
    assert stored[("demo.nl", "")].dmarc is Verdict.WARNING


async def test_a_check_can_be_forgotten(engine: AsyncEngine) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.save_mail_domain_check(check("s1"))
        await tx.save_mail_domain_check(check(""))
    async with uow.locked() as tx:
        await tx.delete_mail_domain_check("demo.nl", "s1")

    async with uow.read() as tx:
        assert [c.selector for c in await tx.get_mail_domain_checks()] == [""]


async def test_a_verdict_that_no_longer_parses_reads_as_unknown(engine: AsyncEngine) -> None:
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        await tx.save_mail_domain_check(check())
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE mail_domain_checks SET spf = 'bogus'"))

    async with uow.read() as tx:
        assert (await tx.get_mail_domain_checks())[0].spf is Verdict.UNKNOWN
