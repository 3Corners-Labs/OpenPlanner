"""Which Webex connection a meeting goes through: the organisation's or the installation's.

ADR 0131 points 2, 4 and 5. A new meeting goes through the organisation's own Webex connection
once it is complete, and through the installation's Service App otherwise (the fallback of one
minor). The booking records the connection that made its meetings (``Booking.video_connection``),
and everything that follows goes through that one: deleting, polling, the guest of the call page,
renaming the guest after the purge, and another meeting of the booking while it still has one
(its trial call, a meeting made again), so all of a booking's meetings sit at one Webex
organisation. Only a booking with no meeting left takes the choice for a new one. Connecting or
disconnecting moves nothing (point 6).
"""

from dataclasses import dataclass

from app.domain.booking import Booking
from app.domain.ports import IntegrationError, OrganisationVideo, VideoProvider


@dataclass(frozen=True)
class ChosenVideo:
    """A provider with the connection it stands for: ``None`` is the installation's."""

    connection: int | None
    provider: VideoProvider

    async def delete_quietly(self, meeting_id: str, host: str | None) -> None:
        """Delete a meeting that lost a race; a failure leaves an empty room that closes itself."""
        if host is not None:
            try:
                await self.provider.delete_meeting(meeting_id, host)
            except IntegrationError:
                return


def has_meeting(booking: Booking) -> bool:
    """Whether the booking still has a meeting at the platform: its own or its trial call's."""
    return booking.meeting is not None or booking.trial is not None


def joins(booking: Booking, connection: int | None) -> bool:
    """Whether a meeting made through ``connection`` may be stored on ``booking``.

    Only when the booking has no meeting yet, or its meetings came through the same connection:
    the booking records one connection for all of them (ADR 0131 point 5). A meeting and a trial
    call made at once through two connections, because the organisation connected in between,
    would otherwise leave one of them where no later call looks.
    """
    return not has_meeting(booking) or booking.video_connection == connection


class VideoChoice:
    """Chooses the provider of a meeting.

    Args:
        installation: The installation's meetings; ``None`` without its Service App.
        organisations: The organisations' own meetings; ``None`` when none can be kept.
    """

    def __init__(
        self,
        installation: VideoProvider | None,
        organisations: OrganisationVideo | None = None,
    ) -> None:
        """Store both sources."""
        self._installation = installation
        self._organisations = organisations

    @property
    def configured(self) -> bool:
        """Whether any meeting can be made at all, by the installation or an organisation."""
        return self._installation is not None or self._organisations is not None

    async def for_new(self, organisation_id: int) -> ChosenVideo | None:
        """Return the provider for a new meeting of ``organisation_id``.

        Its own complete Webex connection first, then the installation's Service App; ``None``
        when there is neither, as for a group without video.
        """
        if self._organisations is not None:
            own = await self._organisations.video(organisation_id)
            if own is not None:
                return ChosenVideo(organisation_id, own)
        if self._installation is not None:
            return ChosenVideo(None, self._installation)
        return None

    async def for_connection(self, connection: int | None) -> ChosenVideo | None:
        """Return the provider of ``connection``: an organisation's id, or ``None``.

        ``None`` when that connection is gone (an organisation that disconnected, or an
        installation without its Service App): its meetings sit where this installation can no
        longer reach them.
        """
        if connection is None:
            return ChosenVideo(None, self._installation) if self._installation else None
        if self._organisations is None:
            return None
        own = await self._organisations.video(connection)
        return ChosenVideo(connection, own) if own is not None else None

    async def for_booking(self, booking: Booking, organisation_id: int) -> ChosenVideo | None:
        """Return the provider for a meeting of ``booking``.

        The booking's connection while it still has a meeting, so its meetings stay together;
        the choice for a new meeting when it has none.
        """
        if has_meeting(booking):
            return await self.for_connection(booking.video_connection)
        return await self.for_new(organisation_id)
