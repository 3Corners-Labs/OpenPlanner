"""The guest token for the participant's call page (ADR 0123 points 6 and 7).

    issue ─► the booking the route already read, after the participant's session was checked
          ─► inside the join window of ``/join/go`` (``join_state``)? else ``NOT_OPEN``
          ─► the booking's own budget of tokens (``admit``)? else ``RATE_LIMITED``; only a real
             attempt, inside the window, counts
          ─► the guest is remembered on the booking (``guest_minted_at``, no personal data)
          ─► the provider mints for the booking's subject under the chosen name
             (refused or unreachable: ``UNAVAILABLE``, one ``integration_error`` on the timeline)
          ─► the token, when it stops being accepted, and the meeting's guest link

The booking is marked *before* the provider is asked, so a guest that exists at the provider
always has the mark the purge needs to rename it (point 7); a failed minting leaves a mark for
a guest that was never made, and the purge then names a nameless one at worst. The token and the
links are returned to the caller and nowhere else: never stored, never put on the timeline,
never in an error. The rule "who may ask" is the caller's (the participant's session and the
form protection); the rules "when" (the join window) and "what is sent" (subject and name) are
here.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from app.domain.booking import Booking
from app.domain.calls import EventKind, JoinState, RedirectClient, join_link, join_state
from app.domain.guest_access import (
    DisplayNameMode,
    GuestAccess,
    GuestKeys,
    guest_display_name,
    guest_subject,
)
from app.domain.integration import IntegrationService
from app.domain.ports import Clock, IntegrationError, OrganisationVideo, UnitOfWork, VideoProvider
from app.domain.scheduling import Group
from app.domain.trial_call import TrialState, trial_state
from app.domain.video_choice import VideoChoice


class TokenRefusal(StrEnum):
    """Why no token was handed out, for a booking that exists."""

    NOT_OPEN = "not_open"
    """Not confirmed, not inside the join window, or without a meeting: what ``/join/go`` sends
    back to the status page for."""
    RATE_LIMITED = "rate_limited"
    """The booking asked for more tokens than its hourly budget allows."""
    UNAVAILABLE = "unavailable"
    """The video platform is not configured, refused or could not be reached."""


REFUSAL_STATUS: dict[TokenRefusal, int] = {
    TokenRefusal.NOT_OPEN: 409,
    TokenRefusal.RATE_LIMITED: 429,
    TokenRefusal.UNAVAILABLE: 503,
}
"""The HTTP status of each refusal, the one table the endpoint answers from."""


@dataclass(frozen=True)
class CallToken:
    """What the call page gets: the guest token and the meeting's guest link.

    Attributes:
        access: The token and when the provider stops accepting it; the token stays out of
            ``repr``.
        link: The meeting's guest link (https only), never the host's.
    """

    access: GuestAccess
    link: str = ""


class CallTokenService:
    """Mints guest tokens for participants who join in the call page.

    Args:
        uow: Remembers that a guest was minted for the booking.
        video: The installation's video provider, or ``None`` without its Service App.
        integration: Records a failed minting on the booking's timeline.
        clock: The current time.
        keys: The keys of the guest subjects (``app.keys.guest_pseudonym_keys``); a guest is
            minted under the first.
        organisation_video: Each organisation's own meetings (ADR 0131): the guest is minted
            by the Service App of the connection that made the booking's meetings.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        video: VideoProvider | None,
        integration: IntegrationService,
        clock: Clock,
        keys: GuestKeys,
        organisation_video: OrganisationVideo | None = None,
    ) -> None:
        """Store the collaborators."""
        self._uow = uow
        self._video = VideoChoice(video, organisation_video)
        self._integration = integration
        self._clock = clock
        self._keys = keys

    async def issue(
        self,
        booking: Booking,
        display: DisplayNameMode,
        term: str,
        admit: Callable[[], bool],
    ) -> CallToken | TokenRefusal:
        """Mint a guest token for ``booking``, or say why not.

        Args:
            booking: The booking, read by the caller after it checked the participant's session.
            display: What the guest is called (``embedded_call_display_name`` of the booking's
                organisation).
            term: The organisation's word for a participant, for ``TERM`` and as the fallback.
            admit: Counts one real attempt against the booking's hourly budget and says whether
                it may go on; called only for a booking that is open now.

        Returns:
            The token and the guest link, or the refusal.
        """
        # The one rule of the join page (``join_state``). The link is not shaped by the group's
        # join client as ``/join/go`` does (``launchApp`` sends the browser to the Webex app):
        # the SDK takes the stored guest link as it is, so the unaltered form is asked for here.
        link = join_link(booking.meeting.link if booking.meeting else None, RedirectClient.CHOICE)
        is_open = join_state(booking, self._clock.now()) is JoinState.OPEN
        return await self._mint(booking, link if is_open else None, display, term, admit)

    async def issue_trial(
        self,
        booking: Booking,
        group: Group,
        display: DisplayNameMode,
        term: str,
        admit: Callable[[], bool],
    ) -> CallToken | TokenRefusal:
        """Mint a guest token for the open trial call of ``booking`` (ADR 0123 point 9).

        The same guest as the appointment's (one per booking, point 7), the same budget and the
        same rules about the token; only the meeting differs: the booking's trial meeting, while
        its trial call is open (``trial_state``). Without an open trial call the answer is
        ``NOT_OPEN``.

        Args:
            booking: The booking, read by the caller after it checked the participant's session.
            group: The booking's group (the trial call's rules are the group's).
            display: As for ``issue``.
            term: As for ``issue``.
            admit: As for ``issue``.
        """
        trial = booking.trial
        link = join_link(trial.meeting.link if trial else None, RedirectClient.CHOICE)
        active = trial_state(booking, group, self._clock.now()) is TrialState.ACTIVE
        return await self._mint(booking, link if active else None, display, term, admit)

    async def _mint(
        self,
        booking: Booking,
        link: str | None,
        display: DisplayNameMode,
        term: str,
        admit: Callable[[], bool],
    ) -> CallToken | TokenRefusal:
        """Mint for ``booking`` when ``link`` (the meeting's, or ``None`` when not open) allows.

        Only an attempt that is open now counts against the booking's budget.
        """
        if booking.id is None:  # pragma: no cover - stored bookings always have an id
            raise ValueError("booking has no id")
        if link is None:
            return TokenRefusal.NOT_OPEN
        chosen = await self._video.for_connection(booking.video_connection)
        if chosen is None:
            return TokenRefusal.UNAVAILABLE
        if not admit():
            return TokenRefusal.RATE_LIMITED
        async with self._uow.locked() as tx:
            await tx.mark_guest_minted(booking.id, self._clock.now())
        try:
            access = await chosen.provider.guest_access(
                guest_subject(booking.id, self._keys()[0]), _name(booking, display, term)
            )
        except IntegrationError as error:
            # The code only: the provider's reason is not asked for on this request (it carries
            # a name), and a token never exists on this path.
            await self._integration.record(
                booking.id, EventKind.INTEGRATION_ERROR, detail=error.code
            )
            return TokenRefusal.UNAVAILABLE
        return CallToken(access, link)


def _name(booking: Booking, display: DisplayNameMode, term: str) -> str:
    """Return the name the guest joins under: the first name or the organisation's word."""
    first = booking.contact.first_name if booking.contact else None
    return guest_display_name(first, display, term)
