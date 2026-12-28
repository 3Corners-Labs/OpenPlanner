"""Review the new bookings of a service and cancel the chosen ones together (ADR 0160 step 2).

Where the alert on a wave of bookings leads. Under the group's *Agenda* tab and the right
``bookings.manage`` with a fresh login, like the other planner actions (``planner_routes``):

    GET  /admin/groups/{slug}/agenda/new-bookings          bookings.manage
         ?days=1|3|7|28                 bookings made in that period, newest first
         &share=…&like=BOOKING_ID       only those that share something with that booking
         &tick=all                      with every box ticked
    POST /admin/groups/{slug}/agenda/new-bookings/review   bookings.manage
         the ticked ones, listed once more with the reason; nothing has changed yet
    POST /admin/groups/{slug}/agenda/new-bookings/cancel   bookings.manage
         ─► 303 back to the list, with how many were cancelled

A booking shows its reference and first name, as in the agenda. A mail domain shows only when
several bookings share it, and a link names a share by a booking's id, never by the domain
(``app.domain.new_bookings``).
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from starlette.responses import HTMLResponse, Response

from app.admin.authz import AdminContext
from app.admin.forms import FormData, raise_refusal, read_form, redirect_done
from app.admin.group_routes import group_page
from app.admin.pages import Locale, SameOrigin
from app.admin.planner_routes import (
    MAX_BULK,
    BookingView,
    ManageBookings,
    booking_view,
    confirmed_ids,
    planner_of,
    reason_field,
)
from app.domain.booking import Booking, ChangeReason
from app.domain.errors import DomainError
from app.domain.new_bookings import (
    SAME_MINUTES,
    NewBooking,
    Share,
    ShareKind,
    narrowed,
    shares_of,
)
from app.domain.scheduling import Group
from app.i18n import BoundGettext
from app.i18n.dates import format_clock, format_day_short, local_day
from app.web.errors import FormError
from app.web.locale import RequestLocale
from app.web.protection import RejectedRequest

router = APIRouter(prefix="/admin", include_in_schema=False)

PERIODS = (1, 3, 7, 28)
"""The periods to choose from, in days: the first is what the alert counts, the last what it
calls usual."""


@dataclass(frozen=True)
class Choice:
    """Which new bookings the page shows, from the query or the form's hidden fields.

    Attributes:
        days: The period, one of ``PERIODS``.
        share: Only bookings that share this with ``like``; ``None`` shows all.
        like: The id of the booking that names the share.
    """

    days: int = PERIODS[0]
    share: ShareKind | None = None
    like: int = 0

    @classmethod
    def parse(cls, days: str, share: str, like: str) -> "Choice":
        """Return the choice; an unknown or malformed value counts as not given."""
        period = next((p for p in PERIODS if str(p) == days), PERIODS[0])
        kind = next((k for k in ShareKind if k.value == share), None)
        if kind is None or not (like.isascii() and like.isdigit() and len(like) <= 12):
            return cls(period)
        return cls(period, kind, int(like))

    def url(self, slug: str, *, tick: bool = False) -> str:
        """Return the page's address for this choice."""
        query: dict[str, object] = {"days": self.days}
        if self.share is not None:
            query |= {"share": self.share.value, "like": self.like}
        if tick:
            query["tick"] = "all"
        return f"/admin/groups/{slug}/agenda/new-bookings?{urlencode(query)}"


@dataclass(frozen=True)
class NewBookingRow:
    """One booking in the list: when it was made and what it shares."""

    booking: BookingView
    made: str
    state: str
    domain: str
    ticked: bool


@dataclass(frozen=True)
class ShareView:
    """One line of *what these bookings share*, with the links that show only those."""

    label: str
    count: int
    href: str
    tick_href: str
    current: bool


def _state(booking: Booking, _: BoundGettext) -> str:
    """Return in words whether the participant confirmed the booking by email."""
    if booking.unverified:
        return _("admin.new_bookings.state_unconfirmed")
    if booking.confirmed_at is not None:
        return _("admin.new_bookings.state_confirmed")
    return _("admin.new_bookings.state_not_asked")


def _label(share: Share, group: Group, locale: RequestLocale) -> str:
    """Return what a share is, in words."""
    _, code = locale.gettext, locale.code
    if share.since is not None:
        return _(
            "admin.new_bookings.share_minutes",
            day=format_day_short(local_day(share.since, group.tz), code),
            start=format_clock(share.since, group.tz, code),
            end=format_clock(share.since + SAME_MINUTES, group.tz, code),
        )
    if share.domain is not None:
        return _("admin.new_bookings.share_domain", domain=share.domain)
    return _("admin.new_bookings.share_unconfirmed")


def _rows(
    bookings: Sequence[NewBooking],
    shown_domains: Collection[str | None],
    ticked: Collection[int] | None,
    group: Group,
    locale: RequestLocale,
) -> list[NewBookingRow]:
    """Return the rows of ``bookings``; ``ticked=None`` ticks every one."""
    code, tz = locale.code, group.tz
    rows = []
    for new in bookings:
        domain = new.trait(ShareKind.DOMAIN)
        rows.append(
            NewBookingRow(
                booking_view(new.booking, group, code),
                f"{format_day_short(local_day(new.made_at, tz), code)}, "
                f"{format_clock(new.made_at, tz, code)}",
                _state(new.booking, locale.gettext),
                str(domain) if domain in shown_domains else "–",
                ticked is None or new.id in ticked,
            )
        )
    return rows


async def _load(request: Request, context: AdminContext, days: int) -> list[NewBooking]:
    """Return the period's bookings the planner may cancel; a refusal becomes its response."""
    try:
        return await planner_of(request).new_bookings(
            context.principal, context.group.group.slug, timedelta(days=days)
        )
    except DomainError as error:
        raise_refusal(error)
        raise


async def _list_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    choice: Choice,
    *,
    tick: bool = False,
    errors: Sequence[FormError] = (),
    status: int = 200,
) -> HTMLResponse:
    """Render the list of new bookings with what they share."""
    group = context.group.group
    every = await _load(request, context, choice.days)
    bookings = every
    if choice.share is not None:
        bookings = narrowed(every, choice.share, choice.like)
        if not bookings:  # cancelled meanwhile: show all, and never with every box ticked
            choice, bookings, tick = Choice(choice.days), every, False
    shares = shares_of(every)
    shown = bookings[:MAX_BULK]
    # A share stays marked when the link names it by another of its bookings.
    members = {new.id for new in bookings}
    return group_page(
        request,
        locale,
        context,
        "admin/new_bookings.html",
        {
            "selection": choice,
            "narrowed": choice.share is not None,
            "all_href": Choice(choice.days).url(group.slug),
            "periods": [(p, Choice(p).url(group.slug), p == choice.days) for p in PERIODS],
            "shares": [
                ShareView(
                    _label(share, group, locale),
                    share.count,
                    (only := Choice(choice.days, share.kind, share.example)).url(group.slug),
                    only.url(group.slug, tick=True),
                    share.kind is choice.share and share.example in members,
                )
                for share in shares
            ],
            "rows": _rows(
                shown,
                {share.domain for share in shares if share.domain},
                None if tick and choice.share is not None else (),
                group,
                locale,
            ),
            "total": len(bookings),
            "limit": MAX_BULK,
            "errors": errors,
        },
        status,
    )


@router.get("/groups/{slug}/agenda/new-bookings", response_class=HTMLResponse)
async def new_bookings(
    request: Request,
    locale: Locale,
    slug: str,
    context: ManageBookings,
    days: str = "",
    share: str = "",
    like: str = "",
    tick: str = "",
) -> HTMLResponse:
    """List the bookings made lately with what they share, to choose the false ones."""
    choice = Choice.parse(days, share, like)
    return await _list_page(request, locale, context, choice, tick=tick == "all")


async def _review_page(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    choice: Choice,
    ids: Collection[int],
    form: FormData,
    status: int = 200,
) -> HTMLResponse:
    """Render the chosen bookings once more, with the reason; none left shows the list again."""
    group = context.group.group
    chosen = [n for n in await _load(request, context, choice.days) if n.id in ids]
    if not chosen:
        error = FormError("bookings", locale.gettext("admin.new_bookings.none_chosen"))
        return await _list_page(request, locale, context, choice, errors=[error], status=422)
    return group_page(
        request,
        locale,
        context,
        "admin/new_bookings_cancel.html",
        {
            "rows": _rows(chosen, (), None, group, locale),
            "ids": ",".join(str(n.id) for n in chosen),
            "confirmed": sum(n.booking.confirmed_at is not None for n in chosen),
            "selection": choice,
            "field": reason_field(form, locale.gettext),
            "back": choice.url(group.slug),
            "errors": form.errors,
        },
        status,
    )


def _choice_of(form: FormData) -> Choice:
    """Return the choice in the form's hidden fields."""
    return Choice.parse(form.text("days"), form.text("share"), form.text("like"))


@router.post("/groups/{slug}/agenda/new-bookings/review", response_class=HTMLResponse)
async def review(
    request: Request, locale: Locale, slug: str, _: SameOrigin, context: ManageBookings
) -> HTMLResponse:
    """Show the ticked bookings once more before anything is cancelled."""
    form = await read_form(request, locale)
    ticked = [name.removeprefix("booking-") for name in form.values if name.startswith("booking-")]
    ids = confirmed_ids(",".join(ticked)) if ticked else frozenset()
    if ids is None:
        raise RejectedRequest(400)
    # Of the fixed reasons, the one that fits: no staffing problem and no failure.
    reason = FormData({"reason": ChangeReason.UNFORESEEN.value}, locale.gettext)
    return await _review_page(request, locale, context, _choice_of(form), ids, reason)


@router.post("/groups/{slug}/agenda/new-bookings/cancel", response_class=HTMLResponse)
async def cancel_chosen(
    request: Request, locale: Locale, slug: str, _: SameOrigin, context: ManageBookings
) -> Response:
    """Cancel exactly the confirmed bookings; each participant gets the cancellation message."""
    form = await read_form(request, locale)
    ids = confirmed_ids(form.text("ids"))
    if ids is None:
        raise RejectedRequest(400)
    choice = _choice_of(form)
    reason = form.choice("reason", {r.value for r in ChangeReason})
    if reason is None:
        return await _review_page(request, locale, context, choice, ids, form, 422)
    try:
        result = await planner_of(request).cancel_many(
            context.principal, slug, ids, ChangeReason(reason)
        )
    except DomainError as error:
        raise_refusal(error)
        raise
    done = "cancelled_some" if result.skipped else "cancelled"
    return redirect_done(Choice(choice.days).url(slug), done, result.done)
