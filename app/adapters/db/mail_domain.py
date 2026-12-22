"""SQL queries of the sender domains' latest DNS verdicts (ADR 0073 step 2).

A mixin of ``SqlTransaction``, so these queries run in the caller's transaction.
``mail_domain_checks`` holds one row per sender domain and DKIM selector. A stored verdict that
no longer parses (a hand-edited row) is read as *unknown*, which the watch never counts as a
worsening, rather than failing the worker's round.
"""

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.adapters.db.models import MailDomainCheckRow
from app.domain.mail_domain import MailDomainCheck, Verdict


def _verdict(raw: str) -> Verdict:
    """Parse a stored verdict; anything unknown counts as unknown."""
    try:
        return Verdict(raw)
    except ValueError:
        return Verdict.UNKNOWN


class MailDomainQueries:
    """The sender domain watch's part of ``SqlTransaction``; needs ``self._session``."""

    _session: AsyncSession

    async def get_mail_domain_checks(self) -> list[MailDomainCheck]:
        """Return the latest verdicts per sender domain and selector."""
        rows = (await self._session.scalars(select(MailDomainCheckRow))).all()
        return [
            MailDomainCheck(
                row.domain,
                row.selector,
                row.checked_at,
                _verdict(row.spf),
                _verdict(row.dkim),
                _verdict(row.dmarc),
            )
            for row in rows
        ]

    async def save_mail_domain_check(self, check: MailDomainCheck) -> None:
        """Replace the stored verdicts of ``check.domain`` with ``check.selector``."""
        await self._session.merge(
            MailDomainCheckRow(
                domain=check.domain,
                selector=check.selector,
                checked_at=check.checked_at,
                spf=check.spf.value,
                dkim=check.dkim.value,
                dmarc=check.dmarc.value,
            )
        )
        await self._session.flush()

    async def delete_mail_domain_check(self, domain: str, selector: str) -> None:
        """Forget the stored verdicts of a sender that is no longer in use."""
        await self._session.execute(
            delete(MailDomainCheckRow).where(
                MailDomainCheckRow.domain == domain, MailDomainCheckRow.selector == selector
            )
        )
