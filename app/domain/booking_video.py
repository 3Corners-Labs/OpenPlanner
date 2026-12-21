"""Whether a booking is a video call and gets a meeting (ADR 0121 row 36).

The one question every place asks that makes, links or shows a booking's meeting: the worker's
``create_video_room``, a planner's retry, the message's join link, the participant's join and
trial call, and the queue. A booking is a video call when its flow is (``has_video``: no flow, a
legacy flow or a video flow); it gets a meeting when, in addition, its service has a video host
(``Group.video_enabled``). A booking of a new flow without video gets neither (A19).

``booking_revision`` is the one read of the flow revision a booking was made under, which also
carries the call's own choices of that flow (ADR 0123 step 12, ``app.domain.call_client``).
"""

from app.domain.booking import Booking
from app.domain.ports import Transaction
from app.domain.scheduling import Group
from app.domain.service_flows import FlowRevision, has_video


async def booking_revision(tx: Transaction, booking: Booking) -> FlowRevision | None:
    """Return the flow revision ``booking`` was made under, ``None`` without one or when gone.

    A booking keeps its revision: a later revision of the flow never changes what this one
    answers (ADR 0121 A23, ADR 0123 point 8).
    """
    if booking.flow is None:
        return None
    return await tx.flow_revision(booking.flow.flow_id, booking.flow.revision)


def video_by_flow(booking: Booking, revision: FlowRevision | None) -> bool:
    """Return whether ``booking`` is a video call by ``revision``, its ``booking_revision``."""
    return has_video(revision, booking.flow is not None)


async def flow_has_video(tx: Transaction, booking: Booking) -> bool:
    """Return whether ``booking`` is a video call by its flow (``has_video``)."""
    return video_by_flow(booking, await booking_revision(tx, booking))


def gets_meeting(booking: Booking, group: Group, revision: FlowRevision | None) -> bool:
    """Return whether ``booking`` gets a meeting: its service has a host and it is a video call.

    ``revision`` is the booking's ``booking_revision``, read by the caller once.
    """
    return group.video_enabled and video_by_flow(booking, revision)
