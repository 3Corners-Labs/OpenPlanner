"""The audit of a check run from *Koppelingen*: one event per run (ADR 0082, ADR 0131).

The Service App check, the registration check and the delivery test of platform
*Koppelingen*, and an organisation's own Service App check on its *Koppelingen*, each record
one event: passed or not, and for an organisation's own check the organisation.
"""

from fastapi import Request

from app.admin.authz import AdminContext, admin_service
from app.domain.audit import Outcome

TESTED = ("passed", "failed")
"""Audit reasons of a Service App check and the delivery test: passed, or not."""

LISTED = ("current", "attention")
"""Audit reasons of a registration check: every registration current, or one needs attention."""


async def record_check(
    request: Request,
    context: AdminContext,
    event: str,
    ok: bool,
    reasons: tuple[str, str],
    *,
    organisation: str | None = None,
) -> None:
    """Audit a check: ``reasons`` is the reason when it passed, and when not.

    ``organisation`` names the organisation whose own connection was checked (ADR 0131).
    """
    await admin_service(request).record(
        context.principal.subject,
        event,
        Outcome.SUCCESS if ok else Outcome.FAILURE,
        reasons[0] if ok else reasons[1],
        organisation=organisation,
    )
