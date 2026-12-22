"""Compose the participant's messages from editable text blocks (ADR 0009, ADR 0022).

Every email uses one fixed layout (HTML plus plain text); an SMS is one text block. Text
comes from the group's own texts first, then the i18n chain (organisation override,
catalogue). Placeholders are filled by the safe formatter in ``app.i18n``. A message carries
the first name, date, time, team and the management link; nothing else. Messages
about an emergency closure (ADR 0024) add the closure's notice: plain text an admin wrote,
escaped like every other value and never a template. Since ADR 0037 §5 they also carry the
closure's copy of the contact options as a fixed block and link to the closure page; the
closure's image is never mailed. A planner's cancellation (ADR 0044) adds the fixed reason
the planner chose, as a text block (``message.reason.<code>``); a planner's move or
cancellation also has an SMS form.

The request to confirm a new booking and its reminder (ADR 0056 §7) go to an address that is
not verified yet: they greet without a name, carry no calendar file or join link, and link to
the confirm page instead of the booking. The first request also offers "this wasn't me", a
link to the cancel page; both pages act only on their POST. The lapse message links to the
group page to book again.
"""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from pathlib import Path
from urllib.parse import urlsplit

from app.domain.booking import Booking, ChangeReason
from app.domain.call_client import chosen_client
from app.domain.change_requests import ChangeAction, ChangeRequest, appointment_code
from app.domain.channels import ChannelKind
from app.domain.closure import Closure
from app.domain.job_plan import JobType
from app.domain.message_texts import GroupTexts
from app.domain.ports import Attachment, OutboundMessage
from app.domain.reschedule_proposal import HeldProposal
from app.domain.scheduling import Group, JoinClient
from app.domain.service_flows import FlowRevision
from app.domain.tokens import token_for_booking
from app.i18n import BoundGettext, Translator
from app.i18n.dates import format_clock, format_day, local_day
from app.jobs.calendar import build_ics
from app.web.contact_labels import block_view
from app.web.templates import create_environment

TEMPLATE_DIR = Path(__file__).parent / "templates"


class ManageLink(Enum):
    """Where a message's link to the booking goes, and the words on it.

    A request to confirm (ADR 0056 §8), a proposed new time (ADR 0057 §8) and a bot's change
    request (ADR 0023 step 2) link to a page that acts only on its POST, so a mail scanner
    opening the link changes nothing.

    The first request to confirm also links the cancel page (``CANCEL``), for "this wasn't me".
    """

    MANAGE = ("", "message.manage_link")
    CONFIRM = ("/confirm", "message.confirm_link")
    PROPOSAL = ("/proposal", "message.proposal_link")
    CHANGE = ("/change", "message.change_request_link")
    CANCEL = ("/cancel", "message.not_me_link")

    def __init__(self, suffix: str, text_key: str) -> None:
        """Bind the path after the management link and the catalogue key of the link text."""
        self.suffix = suffix
        self.text_key = text_key


@dataclass(frozen=True)
class MessageKind:
    """Catalogue keys of one message type, written out so the catalogue test can see them.

    Attributes:
        subject_key: Subject line.
        intro_key: First paragraph.
        includes_manage_link: Whether the management link is in the message.
        cancels_event: Whether the calendar attachment removes the event.
        sms_key: The text of the SMS form, if the message has one.
        manage_key: Text above the management link.
        closure_notice: Whether the closure's notice is part of the message (the appointment
            is on hold: no join link and no calendar attachment either).
        rebook: A planner's request to choose a new time (ADR 0044): no join link, and the
            deadline in the texts is when the request lapses (``Booking.rebook_by``).
        calendar: Whether the email carries the calendar attachment.
        confirm: A request to confirm a new booking (ADR 0056): no name, link to the confirm
            page, and the deadline in the texts is ``Booking.confirm_by``.
        book_again: Whether the message links to the group page to make a new appointment.
        anonymous: The address is not verified, so the greeting names nobody (ADR 0056 §7, and
            a refusal, ADR 0066 step 8). A request to confirm is anonymous too.
        not_me: Whether the message also offers "this wasn't me": a link to the cancel page,
            which, like the confirm page, acts only on its POST (ADR 0056 §8).
        link: Where the link to the booking goes (``ManageLink``); only the plain management
            link carries the join and trial links.
    """

    subject_key: str
    intro_key: str
    includes_manage_link: bool
    cancels_event: bool
    sms_key: str | None = None
    manage_key: str = "message.manage"
    closure_notice: bool = False
    rebook: bool = False
    calendar: bool = True
    confirm: bool = False
    book_again: bool = False
    anonymous: bool = False
    not_me: bool = False
    link: ManageLink = ManageLink.MANAGE

    @property
    def proposal(self) -> bool:
        """Whether it is about a proposed new time (ADR 0057).

        Its texts name the proposed moment (``new_date``, ``new_time``) and its deadline is the
        proposal's ``confirm_by``.
        """
        return self.link is ManageLink.PROPOSAL

    @property
    def change_request(self) -> bool:
        """Whether it asks to confirm a bot's change request (ADR 0023 step 2).

        Its kind follows the request's action (``CHANGE_REQUEST_KINDS``) and its deadline is the
        request's ``expires_at``.
        """
        return self.link is ManageLink.CHANGE


def _change_request_kind(intro_key: str, sms_key: str) -> MessageKind:
    """Return the message asking to confirm a bot's cancel or move (ADR 0023 step 2)."""
    return MessageKind(
        "message.change_request.subject",
        intro_key,
        True,
        False,
        sms_key,
        manage_key="message.manage_change_request",
        calendar=False,
        link=ManageLink.CHANGE,
    )


CHANGE_REQUEST_KINDS: dict[ChangeAction, MessageKind] = {
    ChangeAction.CANCEL: _change_request_kind(
        "message.change_request.intro_cancel", "message.change_request.sms_cancel"
    ),
    ChangeAction.RESCHEDULE: _change_request_kind(
        "message.change_request.intro_reschedule", "message.change_request.sms_reschedule"
    ),
}
"""The message of a change request per action (ADR 0023 step 2)."""


MESSAGE_KINDS: dict[JobType, MessageKind] = {
    # ADR 0023 step 2: the job's kind; ``compose`` takes the one of the request's action.
    JobType.SEND_CHANGE_REQUEST: CHANGE_REQUEST_KINDS[ChangeAction.CANCEL],
    JobType.SEND_CONFIRMATION: MessageKind(
        "message.confirmation.subject", "message.confirmation.intro", True, False
    ),
    JobType.SEND_CHANGE: MessageKind(
        "message.change.subject", "message.change.intro", True, False, "message.change.sms"
    ),
    JobType.SEND_REMINDER: MessageKind(
        "message.reminder.subject", "message.reminder.intro", True, False, "message.reminder.sms"
    ),
    JobType.SEND_CANCELLATION: MessageKind(
        "message.cancellation.subject",
        "message.cancellation.intro",
        False,
        True,
        "message.cancellation.sms",
    ),
    JobType.SEND_SUSPENSION: MessageKind(
        "message.suspension.subject",
        "message.suspension.intro",
        True,
        False,
        manage_key="message.manage_suspended",
        closure_notice=True,
    ),
    JobType.SEND_CLOSURE_UPDATE: MessageKind(
        "message.closure_update.subject",
        "message.closure_update.intro",
        True,
        False,
        manage_key="message.manage_suspended",
        closure_notice=True,
    ),
    JobType.SEND_REINSTATEMENT: MessageKind(
        "message.reinstatement.subject", "message.reinstatement.intro", True, False
    ),
    # ADR 0044: a planner asked the participant to choose a new time; the old time is removed
    # from their calendar with the request, and the request lapses at ``rebook_by``.
    JobType.SEND_REBOOK_REQUEST: MessageKind(
        "message.rebook_request.subject",
        "message.rebook_request.intro",
        True,
        True,
        "message.rebook_request.sms",
        manage_key="message.manage_rebook",
        rebook=True,
    ),
    JobType.SEND_REBOOK_REMINDER: MessageKind(
        "message.rebook_reminder.subject",
        "message.rebook_reminder.intro",
        True,
        True,
        "message.rebook_reminder.sms",
        manage_key="message.manage_rebook",
        rebook=True,
        calendar=False,
    ),
    JobType.SEND_REBOOK_LAPSED: MessageKind(
        "message.rebook_lapsed.subject",
        "message.rebook_lapsed.intro",
        False,
        True,
        "message.rebook_lapsed.sms",
        rebook=True,
        calendar=False,
    ),
    # ADR 0056: confirm a new booking by email link; it lapses at ``confirm_by``.
    JobType.SEND_CONFIRM_REQUEST: MessageKind(
        "message.confirm_request.subject",
        "message.confirm_request.intro",
        True,
        False,
        manage_key="message.manage_confirm",
        calendar=False,
        confirm=True,
        not_me=True,
        link=ManageLink.CONFIRM,
    ),
    JobType.SEND_CONFIRM_REMINDER: MessageKind(
        "message.confirm_reminder.subject",
        "message.confirm_reminder.intro",
        True,
        False,
        manage_key="message.manage_confirm",
        calendar=False,
        confirm=True,
        link=ManageLink.CONFIRM,
    ),
    # ADR 0057: a proposed new time, held until its deadline; the old time leaves the calendar.
    JobType.SEND_RESCHEDULE_PROPOSAL: MessageKind(
        "message.reschedule_proposal.subject",
        "message.reschedule_proposal.intro",
        True,
        True,
        "message.reschedule_proposal.sms",
        manage_key="message.manage_proposal",
        link=ManageLink.PROPOSAL,
    ),
    JobType.SEND_PROPOSAL_REMINDER: MessageKind(
        "message.proposal_reminder.subject",
        "message.proposal_reminder.intro",
        True,
        True,
        "message.proposal_reminder.sms",
        manage_key="message.manage_proposal",
        calendar=False,
        link=ManageLink.PROPOSAL,
    ),
    # ADR 0057 point 9: the proposed time was released; choosing stays possible until the lapse.
    JobType.SEND_PROPOSAL_RELEASED: MessageKind(
        "message.proposal_released.subject",
        "message.proposal_released.intro",
        True,
        True,
        "message.proposal_released.sms",
        manage_key="message.manage_rebook",
        rebook=True,
        calendar=False,
    ),
    JobType.SEND_UNCONFIRMED_LAPSED: MessageKind(
        "message.unconfirmed_lapsed.subject",
        "message.unconfirmed_lapsed.intro",
        False,
        False,
        calendar=False,
        confirm=True,
        book_again=True,
    ),
    # ADR 0066 step 8: the address had reached its limit; the page said "check your email".
    # Unverified address, so no name, and no link: the refused booking has nothing to manage.
    JobType.SEND_REFUSAL: MessageKind(
        "message.refused.subject",
        "message.refused.intro",
        False,
        False,
        calendar=False,
        anonymous=True,
    ),
}


TEAM_TEXTS: dict[JobType, tuple[str, str]] = {
    JobType.SEND_TEAM_INVITE: ("message.team_invite.subject", "message.team_invite.intro"),
    JobType.SEND_TEAM_CANCEL: ("message.team_cancel.subject", "message.team_cancel.intro"),
}
"""Subject and first paragraph of the team's invite and its withdrawal (ADR 0043)."""


class _Texts:
    """``_()`` that prefers the group's own text of a block (ADR 0022)."""

    def __init__(self, gettext: BoundGettext, texts: GroupTexts) -> None:
        """Bind the locale's catalogue lookup and the group's texts."""
        self._ = gettext
        self._texts = texts

    def __call__(self, key: str, /, **params: object) -> str:
        """Return the group's text for ``key`` if it has one, else the i18n text."""
        own = self._texts.get((self._.locale, key))
        return self._.format(own, **params) if own is not None else self._(key, **params)


REASON_KEYS: dict[ChangeReason, str] = {
    ChangeReason.STAFFING: "message.reason.staffing",
    ChangeReason.TECHNICAL: "message.reason.technical",
    ChangeReason.UNFORESEEN: "message.reason.unforeseen",
}
"""The text block of each planner's reason (ADR 0044), written out for the catalogue test."""

_JOIN_TEXT_KEYS: dict[JoinClient, str] = {
    JoinClient.BROWSER: "message.join",
    JoinClient.CHOICE: "message.join_choice",
    # Neutral on purpose: true whether the call opens in our page or, while the platform switch is
    # off, in the video platform's web app, and it names no supplier (ADR 0123 point 14).
    JoinClient.EMBEDDED: "message.join_embedded",
}
"""The text about how the call opens, per join client; every client has one (a test checks)."""


def _deadline(
    kind: MessageKind,
    booking: Booking,
    group: Group,
    proposal: HeldProposal | None = None,
    change: ChangeRequest | None = None,
) -> datetime:
    """Return the deadline the message names: a lapse of a request, else the change one."""
    if kind.proposal and proposal is not None:
        return proposal.confirm_by
    if kind.change_request and change is not None:
        return change.expires_at
    if kind.rebook and booking.rebook_by is not None:
        return booking.rebook_by
    if kind.confirm and booking.confirm_by is not None:
        return booking.confirm_by
    return group.change_deadline(booking.start)


def _new_moment(
    booking: Booking, proposal: HeldProposal | None, change: ChangeRequest | None
) -> tuple[datetime, datetime] | None:
    """Return the start and end of the new time a message names: proposed or requested."""
    if proposal is not None:
        return proposal.start, proposal.end
    if change is not None and change.target_start is not None:
        return change.target_start, change.target_start + (booking.end - booking.start)
    return None


def _shows_code(kind: MessageKind) -> bool:
    """Return whether a message shows the appointment code: one that links to the booking."""
    return kind.includes_manage_link and kind.link is ManageLink.MANAGE and not kind.rebook


def _reason(booking: Booking, _: "_Texts") -> str | None:
    """Return the text of the planner's reason for ``booking``, if it has one."""
    return _(REASON_KEYS[booking.change_reason]) if booking.change_reason else None


class MessageComposer:
    """Builds the email or SMS for a message job.

    Args:
        translator: The application translator.
        token_key: Server key for re-deriving the management token (ADR 0011).
        public_base_url: Base URL of the booking pages, e.g. ``https://afspraak.example.nl``.
        previous_token_key: ``MANAGEMENT_TOKEN_KEY_PREVIOUS`` during a rotation (ADR 0094), so
            a booking made under it keeps the link it was given.
    """

    def __init__(
        self,
        translator: Translator,
        token_key: bytes,
        public_base_url: str,
        previous_token_key: bytes | None = None,
    ) -> None:
        """Prepare the template environment."""
        self._translator = translator
        self._token_keys = (token_key, *([previous_token_key] if previous_token_key else []))
        self._base_url = public_base_url.rstrip("/")
        self._calendar_host = urlsplit(self._base_url).hostname or "openplanner"
        self._environment = create_environment([TEMPLATE_DIR])

    @property
    def translator(self) -> Translator:
        """The application translator, for texts composed elsewhere from the same catalogue."""
        return self._translator

    async def refresh(self) -> None:
        """Bring the organisations' own texts up to date before a message is composed."""
        await self._translator.refresh()

    def manage_url(self, booking: Booking) -> str:
        """Return the participant's management link for ``booking``."""
        token = token_for_booking(self._token_keys, booking.token_salt, booking.token_hash)
        return f"{self._base_url}/b/{token}"

    def compose(
        self,
        job_type: JobType,
        booking: Booking,
        group: Group,
        now: datetime,
        *,
        channel: ChannelKind = ChannelKind.EMAIL,
        texts: GroupTexts | None = None,
        closure: Closure | None = None,
        product_footer: bool = True,
        proposal: HeldProposal | None = None,
        change: ChangeRequest | None = None,
        show_code: bool = False,
        video: bool = True,
        flow: FlowRevision | None = None,
    ) -> OutboundMessage:
        """Return the message for ``job_type`` on ``channel``.

        Args:
            job_type: Which message.
            booking: The booking it is about (with its contact details).
            group: The booking's group.
            now: Stamp of the calendar entry.
            channel: Email or SMS (SMS exists for reminders).
            texts: The group's own texts; catalogue texts where it has none.
            closure: For closure messages: the closure whose notice they carry.
            product_footer: Whether the HTML part ends with "Appointments via OpenPlanner" and
                the product mark (ADR 0060 §6, the organisation's class D setting). The
                plain-text part never carries it.
            proposal: For a proposed new time: the proposal it is about (ADR 0057).
            change: For a bot's change request: the request it is about (ADR 0023 step 2).
            show_code: Whether the message shows the appointment code (the
                organisation's ``agent_change_requests_enabled``); only a message that links to
                the booking itself shows it.
            video: Whether the booking is a video call by its flow
                (``app.domain.booking_video``): a booking of a flow without video gets no join
                link, even when its service has a video host (ADR 0121 row 36).
            flow: The flow revision the booking was made under (``booking_revision``), whose own
                client says how the call opens (ADR 0123 step 12).

        Raises:
            KeyError: If ``job_type`` is not a message job.
            ValueError: If the booking's personal data has been purged, it has no phone
                number for an SMS, the message has no SMS form, a closure message has no
                closure, a proposal message has no proposal, or a change request message has
                no request.
        """
        kind = CHANGE_REQUEST_KINDS[change.action] if change else MESSAGE_KINDS[job_type]
        # ADR 0056 §7: e.g. cancelled by "this wasn't me". The email only: the planner sends
        # an unverified booking nothing by SMS (``booking_changes.cancel``).
        if booking.unverified:
            kind = replace(kind, anonymous=True, calendar=False)
        if booking.contact is None:
            raise ValueError("booking has no contact details")
        if kind.closure_notice and closure is None:
            raise ValueError("closure message without a closure")
        if kind.proposal and proposal is None:
            raise ValueError("proposal message without a proposal")
        if kind.change_request and change is None:
            raise ValueError("change request message without a request")
        gettext = self._translator.bind(booking.locale, group.organisation_id, group.id)
        _ = _Texts(gettext, texts or {})
        if channel is ChannelKind.SMS:
            return self._sms(kind, booking, group, _, proposal, change)
        tz, locale = group.tz, booking.locale
        date = format_day(local_day(booking.start, tz), locale)
        start_time = format_clock(booking.start, tz, locale)
        end_time = format_clock(booking.end, tz, locale)
        deadline = _deadline(kind, booking, group, proposal, change)
        deadline_text = (
            f"{format_day(local_day(deadline, tz), locale)}, {format_clock(deadline, tz, locale)}"
        )
        params = {"date": date, "time": start_time, "group_name": group.name}
        if kind.rebook or kind.proposal or kind.change_request:
            params["deadline"] = deadline_text
        when = f"{date}, {start_time}–{end_time}"
        moment = _new_moment(booking, proposal, change)
        if moment is not None:
            params["new_date"] = format_day(local_day(moment[0], tz), locale)
            params["new_time"] = format_clock(moment[0], tz, locale)
            new_end = format_clock(moment[1], tz, locale)
            when = f"{params['new_date']}, {params['new_time']}–{new_end}"
        link = self.manage_url(booking)
        manage_url = f"{link}{kind.link.suffix}" if kind.includes_manage_link else None
        on_hold = kind.closure_notice
        join_url = (
            f"{manage_url}/join"
            if manage_url
            and group.video_enabled
            and video
            and not on_hold
            and not kind.rebook
            and kind.link is ManageLink.MANAGE
            else None
        )
        greeting = (
            _("message.greeting_anonymous")  # ADR 0056 §7: the address is not verified yet
            if kind.confirm or kind.anonymous
            else _("message.greeting", first_name=booking.contact.first_name)
        )
        context = {
            "locale": locale,
            "subject": _(kind.subject_key, **params),
            "greeting": greeting,
            "intro": _(kind.intro_key, **params),
            "when_label": _("message.proposed_when" if moment is not None else "message.when"),
            "code_label": _("message.appointment_code"),
            "code": appointment_code(self._token_keys, booking)
            if show_code and _shows_code(kind)
            else None,
            "when": when,
            "team_label": _("message.team"),
            "group_name": group.name,
            "manage_url": manage_url,
            "notice_label": (closure.heading(locale) if closure else None)
            or _("message.closure_notice"),
            "notice": closure.notice(locale) if closure and on_hold else None,
            "contacts": block_view(closure.contacts, locale, gettext)
            if closure and on_hold
            else None,
            "closure_url": f"{self._base_url}/g/{group.slug}/closure" if on_hold else None,
            "closure_text": _("message.closure_page"),
            "closure_link": _("message.closure_page_link"),
            "reason_label": _("message.reason"),
            "reason": _reason(booking, _),
            "manage_text": _(kind.manage_key, deadline=deadline_text),
            "manage_link": _(kind.link.text_key),
            "book_url": f"{self._base_url}/g/{group.slug}" if kind.book_again else None,
            "book_text": _("message.book_again"),
            "book_link": _("message.book_again_link"),
            "not_me_url": f"{link}{ManageLink.CANCEL.suffix}" if kind.not_me else None,
            "not_me_text": _("message.not_me"),
            "not_me_link": _(ManageLink.CANCEL.text_key),
            "join_url": join_url,
            "join_text": _(_JOIN_TEXT_KEYS[chosen_client(group, flow)]),
            "join_link": _("message.join_link"),
            "trial_url": f"{manage_url}/test" if join_url and group.trial_call_enabled else None,
            "trial_text": _("message.trial"),
            "trial_link": _("message.trial_link"),
            "signoff": _("message.signoff", group_name=group.name),
            "product_footer": {
                "via": _("site.product_footer_via"),
                "name": _("site.product_name"),
                "mark_url": f"{self._base_url}/static/brand/mark-48.png",
            }
            if product_footer
            else None,
        }
        attachments: tuple[Attachment, ...] = ()
        if not on_hold and kind.calendar:  # on hold: leave the participant's calendar alone
            attachments = (self._calendar(kind, booking, group, now, manage_url, _),)
        return OutboundMessage(
            channel=ChannelKind.EMAIL,
            recipient=booking.contact.email,
            subject=str(context["subject"]),
            text=self._environment.get_template("email/message.txt").render(context),
            html=self._environment.get_template("email/message.html").render(context),
            attachments=attachments,
        )

    def compose_team_invite(
        self, job_type: JobType, booking: Booking, group: Group, now: datetime, locale: str
    ) -> OutboundMessage:
        """Return the calendar invite to an own-queue team, or its withdrawal (ADR 0043).

        Sent to ``group.calendar_invite_address`` in the organisation's ``locale``, in the same
        fixed layout as the participant's mail. It carries the first name (the invite only), the
        booking reference, the time and a link to the group's queue: never the meeting link,
        which an agent gets by claiming, nor any other personal data.

        Raises:
            ValueError: If the group sends no invite or the booking has no contact details.
        """
        address = group.calendar_invite_address
        if not group.sends_team_invite or address is None or booking.contact is None:
            raise ValueError("no team invite for this booking")
        cancel = job_type is JobType.SEND_TEAM_CANCEL
        _ = self._translator.bind(locale, group.organisation_id, group.id)
        tz = group.tz
        date = format_day(local_day(booking.start, tz), locale)
        start_time = format_clock(booking.start, tz, locale)
        params = {
            "date": date,
            "time": start_time,
            "group_name": group.name,
            "reference": booking.reference,
            "first_name": booking.contact.first_name,
        }
        subject_key, intro_key = TEAM_TEXTS[job_type]
        queue_url = f"{self._base_url}/admin/groups/{group.slug}/queue"
        context = {
            "locale": locale,
            "subject": _(subject_key, **params),
            "greeting": _("message.team_invite.greeting"),
            "intro": _(intro_key, **params),
            "when_label": _("message.when"),
            "when": f"{date}, {start_time}–{format_clock(booking.end, tz, locale)}",
            "team_label": _("message.team"),
            "group_name": group.name,
            "notice": None,
            "contacts": None,
            "closure_url": None,
            "reason": None,
            "join_url": None,
            "trial_url": None,
            "book_url": None,
            "not_me_url": None,
            "manage_url": None if cancel else queue_url,
            "manage_text": _("message.team_invite.queue"),
            "manage_link": _("message.team_invite.queue_link"),
            "signoff": _("message.team_invite.signoff"),
            # The team's own mailbox needs no "Appointments via OpenPlanner" (ADR 0060 §6).
            "product_footer": None,
            "code": None,  # the appointment code is the participant's (ADR 0023 step 2)
        }
        calendar = build_ics(
            uid=f"booking-{booking.id}-team@{self._calendar_host}",
            start=booking.start,
            end=booking.end,
            summary=_("message.team_invite.summary", **params),
            description=str(context["intro"]),
            url=None if cancel else queue_url,
            stamp=now,
            cancelled=cancel,
            invite=address,
            sequence=int(now.timestamp()) // 60,
        )
        return OutboundMessage(
            channel=ChannelKind.EMAIL,
            recipient=address,
            subject=str(context["subject"]),
            text=self._environment.get_template("email/message.txt").render(context),
            html=self._environment.get_template("email/message.html").render(context),
            attachments=(Attachment("afspraak.ics", "text/calendar", calendar),),
        )

    def _calendar(
        self,
        kind: MessageKind,
        booking: Booking,
        group: Group,
        now: datetime,
        manage_url: str | None,
        _: "_Texts",
    ) -> Attachment:
        """Return the ``.ics`` attachment for ``booking``.

        Its event is the one of the booking the participant first made, whatever moved since
        (``Booking.calendar_key``), at the booking's revision; read from the booking alone.
        """
        calendar = build_ics(
            uid=f"booking-{booking.calendar_key}@{self._calendar_host}",
            start=booking.start,
            end=booking.end,
            summary=_("message.calendar_summary", group_name=group.name),
            description=manage_url or "",
            url=manage_url,
            stamp=now,
            cancelled=kind.cancels_event,
            sequence=booking.calendar_revision(removes=kind.cancels_event),
        )
        return Attachment("afspraak.ics", "text/calendar", calendar)

    def _sms(
        self,
        kind: MessageKind,
        booking: Booking,
        group: Group,
        _: _Texts,
        proposal: HeldProposal | None = None,
        change: ChangeRequest | None = None,
    ) -> OutboundMessage:
        """Return the SMS: one text block with first name, moment, team and the manage link.

        A proposal's SMS also names the proposed moment and links to the page that confirms it;
        so does a change request's, with the requested new time if it has one.
        """
        contact = booking.contact
        if kind.sms_key is None or contact is None or contact.phone is None:
            raise ValueError("message has no SMS form or the booking no phone number")
        moment = _new_moment(booking, proposal, change)
        moments = (
            {
                "new_date": format_day(local_day(moment[0], group.tz), booking.locale),
                "new_time": format_clock(moment[0], group.tz, booking.locale),
            }
            if moment is not None
            else {}
        )
        text = _(
            kind.sms_key,
            first_name=contact.first_name,
            date=format_day(local_day(booking.start, group.tz), booking.locale),
            time=format_clock(booking.start, group.tz, booking.locale),
            group_name=group.name,
            manage_url=f"{self.manage_url(booking)}{kind.link.suffix}",
            reason=_reason(booking, _) or "",
            deadline=format_day(
                local_day(_deadline(kind, booking, group, proposal, change), group.tz),
                booking.locale,
            ),
            **moments,
        )
        return OutboundMessage(ChannelKind.SMS, contact.phone, "", text)
