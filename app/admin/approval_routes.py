"""*Approvals*: the heavy changes that wait, and what can be done with them (ADR 0162 step 4).

    GET  /admin/approvals                          what waits, and what is lately over
    POST /admin/approvals/{change_id}/approve      by another superuser (two people)
    POST /admin/approvals/{change_id}/stop         by any superuser, also who proposed it
    POST /admin/approvals/{change_id}/carry-out    by who proposed it, once it is approved

All need ``settings.platform.manage``, the superuser's own. Approving and carrying out also need
a real login; stopping does not, because it takes nothing away that cannot be proposed again.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.responses import HTMLResponse, Response

from app.admin.approval_gate import PASSPHRASE, PASSPHRASE_REPEAT, held_changes, replay
from app.admin.authz import AdminContext, Proof, RequirePermission
from app.admin.forms import (
    CODE_MESSAGES,
    done_message,
    noted_refusals,
    raise_refusal,
    read_form,
    redirect_done,
)
from app.admin.pages import Locale, SameOrigin, admin_moment
from app.admin.pages import page as _page
from app.domain.authorization import Permission
from app.domain.errors import DomainError, ErrorCode
from app.domain.held_changes import ApprovalMode, HeldChange, HeldKind, HeldState, Line
from app.i18n import BoundGettext
from app.web.held_change_labels import HELD_LABELS
from app.web.locale import RequestLocale

router = APIRouter(prefix="/admin", include_in_schema=False)

URL = "/admin/approvals"
View = Annotated[AdminContext, Depends(RequirePermission(Permission.SETTINGS_PLATFORM_MANAGE))]
Stop = Annotated[
    AdminContext, Depends(RequirePermission(Permission.SETTINGS_PLATFORM_MANAGE, fresh=True))
]
Decide = Annotated[
    AdminContext,
    Depends(
        RequirePermission(
            Permission.SETTINGS_PLATFORM_MANAGE,
            proof=Proof.EVERYONE,
        )
    ),
]

MODE_LABELS: dict[ApprovalMode, str] = {
    ApprovalMode.NONE: "admin.approvals.mode.none",
    ApprovalMode.TWO_PEOPLE: "admin.approvals.mode.two_people",
    ApprovalMode.ONE_ADMINISTRATOR: "admin.approvals.mode.one_administrator",
}
"""What the installation chose, in a sentence; ``{hours}`` is the waiting time."""
STATE_LABELS: dict[HeldState, tuple[str, str]] = {
    HeldState.WAITING: ("admin.approvals.state.waiting", "warning"),
    HeldState.APPROVED: ("admin.approvals.state.approved", "accent"),
    HeldState.CARRYING_OUT: ("admin.approvals.state.carrying_out", "accent"),
    HeldState.INTERRUPTED: ("admin.approvals.state.interrupted", "warning"),
    HeldState.CARRIED_OUT: ("admin.approvals.state.carried_out", "success"),
    HeldState.STOPPED: ("admin.approvals.state.stopped", "danger"),
    HeldState.LAPSED: ("admin.approvals.state.lapsed", ""),
}
"""Label and tone per state."""


@dataclass(frozen=True)
class LineView:
    """One line of a change, in words; ``about`` ones say what it is about."""

    label: str
    before: str
    after: str
    about: bool = False


@dataclass(frozen=True)
class ChangeView:
    """A held change as the page shows it.

    Attributes:
        id: Its number, for the forms.
        name: What it does.
        organisation: The slug of the organisation it is about, or ``""``.
        proposer: Who proposed it.
        at: When.
        state: Its state in words.
        tone: The chip's tone.
        next: What it waits for, in a sentence; empty when it is over.
        about: What it is about.
        lines: What it changes.
        can_approve: Whether this admin may approve it.
        can_carry_out: Whether this admin may carry it out now.
        passphrase: Whether that asks the passphrase again.
        repeat: Whether it is a new passphrase, typed twice.
        mistyped: Whether the two passphrases that were typed differ.
    """

    id: int | None
    name: str
    organisation: str
    proposer: str
    at: str
    state: str
    tone: str
    next: str
    about: list[LineView]
    lines: list[LineView]
    can_approve: bool
    can_carry_out: bool
    passphrase: bool
    repeat: bool
    mistyped: bool


@router.get("/approvals", response_class=HTMLResponse)
async def approvals(request: Request, locale: Locale, context: View) -> Response:
    """Show what waits for approval, and what is lately over."""
    return await _render(request, locale, context)


@router.post("/approvals/{change_id}/approve", response_class=HTMLResponse)
async def approve(
    request: Request, locale: Locale, change_id: int, _: SameOrigin, context: Decide
) -> Response:
    """Approve a change of another superuser."""
    try:
        await held_changes(request).approve(context.principal, change_id)
    except DomainError as error:
        raise_refusal(error)
        return await _render(request, locale, context, [_message(locale, error)])
    return redirect_done(URL, "change_approved")


@router.post("/approvals/{change_id}/stop", response_class=HTMLResponse)
async def stop(
    request: Request, locale: Locale, change_id: int, _: SameOrigin, context: Stop
) -> Response:
    """Stop a change."""
    try:
        await held_changes(request).stop(context.principal, change_id)
    except DomainError as error:
        raise_refusal(error)
        return await _render(request, locale, context, [_message(locale, error)])
    return redirect_done(URL, "change_stopped")


@router.post("/approvals/{change_id}/carry-out", response_class=HTMLResponse)
async def carry_out(
    request: Request, locale: Locale, change_id: int, _: SameOrigin, context: Decide
) -> Response:
    """Make an approved change: its own route answers.

    A refusal there puts the change back and is told here, where it still waits, and not on the
    page of that route, whose button would propose it a second time.
    """
    form = await read_form(request, locale)
    service = held_changes(request)
    typed = form.values.get(PASSPHRASE)
    if typed != form.values.get(PASSPHRASE_REPEAT, typed):
        message = locale.gettext("admin.approvals.passphrase_differs")
        return await _render(request, locale, context, [message], mistyped=change_id)
    try:
        change = await service.claim(context.principal, change_id)
    except DomainError as error:
        raise_refusal(error)
        return await _render(request, locale, context, [_message(locale, error)])
    done = False
    try:
        with noted_refusals() as refusals:
            response = await replay(request, change, form.values)
        done = _made(response, change.kind, refusals)
    finally:
        await (service.finish(change) if done else service.release(change))
    if done:
        return response
    messages = [locale.gettext("admin.approvals.refused")]
    if refusals:
        messages.append(_message(locale, refusals[-1]))
    return await _render(request, locale, context, messages)


def _made(response: Response, kind: HeldKind, refusals: Sequence[DomainError]) -> bool:
    """Whether the change was made: its route did not refuse it.

    The provider's mail goes after the change of an account. When only that fails, the account is
    as it was approved, and the route's own page says that the mail did not go. Of a new password
    the mail is all there is.
    """
    if refusals:
        mail_only = all(error.code is ErrorCode.STAFF_MAIL_FAILED for error in refusals)
        return mail_only and kind is not HeldKind.SUPERUSER_RESET
    return response.status_code < 400


def _message(locale: RequestLocale, error: DomainError) -> str:
    """Return a refusal in words."""
    return locale.gettext(CODE_MESSAGES.get(error.code, "error.invalid_request"))


async def _render(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    errors: Sequence[str] = (),
    *,
    mistyped: int | None = None,
) -> HTMLResponse:
    """Render the page, with why an action was refused when it was."""
    _ = locale.gettext
    service = held_changes(request)
    sentence = approval_sentence(request, locale)
    changes = await service.changes(context.principal)
    names = {m.subject: m.display_name for m in await service.superusers()}

    def moment(at: datetime) -> str:
        return admin_moment(request, locale, at)

    def view(change: HeldChange) -> ChangeView:
        label, tone = STATE_LABELS[change.state]
        mine = change.proposer == context.principal.subject
        two = change.mode is ApprovalMode.TWO_PEOPLE
        lines = [_line(line, _) for line in change.request.lines] if change.request else []
        return ChangeView(
            id=change.id,
            name=_(HELD_LABELS[change.kind]),
            organisation=change.organisation or "",
            proposer=names.get(change.proposer, change.proposer),
            at=moment(change.proposed_at),
            state=_(label),
            tone=tone,
            next=_next(change, _, mine, moment(change.ripe_at) if change.ripe_at else "")
            if change.state.open
            else "",
            about=[line for line in lines if line.about],
            lines=[line for line in lines if not line.about],
            can_approve=two and change.state is HeldState.WAITING and not mine,
            can_carry_out=mine and change.state is HeldState.APPROVED,
            passphrase=bool(change.request and change.request.passphrase),
            repeat=change.kind is HeldKind.CONFIGURATION_EXPORT,
            mistyped=change.id == mistyped,
        )

    response = _page(
        request,
        locale,
        "admin/approvals.html",
        context.principal,
        {
            "mode": sentence.text,
            "chosen": sentence.chosen,
            "open": [view(c) for c in changes if c.state.open],
            "closed": [view(c) for c in changes if not c.state.open],
            "done": done_message(request, _),
            "errors": errors,
        },
    )
    response.status_code = 409 if errors else 200
    return response


@dataclass(frozen=True)
class ApprovalSentence:
    """Who approves a heavy change here, in a sentence, and whether that was chosen."""

    text: str
    chosen: bool


def approval_sentence(request: Request, locale: RequestLocale) -> ApprovalSentence:
    """Return what the installation chose, for this page and *System status*."""
    policy = held_changes(request).policy
    hours = int(policy.wait.total_seconds() // 3600)
    return ApprovalSentence(
        locale.gettext(MODE_LABELS[policy.mode], hours=hours),
        policy.mode is not ApprovalMode.NONE,
    )


def _next(change: HeldChange, _: BoundGettext, mine: bool, ripe: str) -> str:
    """Return what an open change waits for."""
    if change.state is HeldState.CARRYING_OUT:
        return ""
    if change.state is HeldState.APPROVED:
        return _("admin.approvals.next.mine" if mine else "admin.approvals.next.theirs")
    if change.mode is ApprovalMode.TWO_PEOPLE:
        return _("admin.approvals.next.second" if mine else "admin.approvals.next.you")
    return _("admin.approvals.next.until", time=ripe) if ripe else _("admin.approvals.next.untold")


def _line(line: Line, _: BoundGettext) -> LineView:
    """Return a line in words; a secret says that it is set and nothing else."""

    def words(value: str | bool) -> str:
        if isinstance(value, bool):
            return _("admin.approvals.on" if value else "admin.approvals.off")
        return ", ".join(_(key) for key in value.split()) if line.keys else value

    label = f"{_(line.label)} {line.detail}".strip()
    if line.secret:
        return LineView(label, "", _("admin.approvals.secret"))
    after = _(line.empty) if line.empty and line.after == "" else words(line.after)
    return LineView(label, words(line.before), after, line.about)
