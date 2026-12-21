"""The booking, planner and request services, built once from the live settings.

The web process and the worker both need them; each used to write the same lambdas, so a new
parameter added in one process left the other on its default. Both call these (ADR 0005).
"""

from collections.abc import Callable

from app.adapters.live_settings import LiveSettings
from app.config import Settings
from app.domain.admin import AdminService
from app.domain.bookability import VideoPolicy
from app.domain.chain_readiness_service import ChainReadinessService
from app.domain.immediate_requests import ImmediateRequests
from app.domain.planner_service import PlannerService
from app.domain.pool_booking import PoolBookings
from app.domain.ports import Clock, UnitOfWork
from app.domain.request_queue import RequestQueue
from app.domain.request_watch import RequestWatch
from app.domain.request_work import RequestWork
from app.domain.services import BookingService
from app.domain.staff_screen_names import StaffScreenNames
from app.domain.system_log import SystemLog
from app.domain.video_gate import VideoGateService
from app.keys import agent_pseudonym_keys, management_token_key, management_token_key_previous
from app.policies import chain_max_age, confirm_policy, proposal_hours, reach


def video_gate(
    uow: UnitOfWork,
    clock: Clock,
    live: LiveSettings,
    readiness: Callable[[], ChainReadinessService],
) -> VideoGateService:
    """Return the gate in front of video bookings with the live limit and policies (ADR 0139)."""
    return VideoGateService(
        readiness,
        lambda: chain_max_age(live.settings),
        lambda org: VideoPolicy(live.for_organisation(org).video_unavailable_policy),
        SystemLog(uow, clock),
    )


def booking_service(
    uow: UnitOfWork,
    clock: Clock,
    settings: Settings,
    live: LiveSettings,
    readiness: Callable[[], ChainReadinessService] | None = None,
) -> BookingService:
    """Return the booking service with each organisation's live rules.

    With ``readiness`` (the web process, which serves participants) a video booking passes the
    gate of ADR 0139; the worker's copy, which only moves existing bookings, takes none.
    """
    return BookingService(
        uow,
        clock,
        management_token_key(settings),
        phone_region=lambda org: live.for_organisation(org).phone_default_region,
        confirm_policy=lambda org: confirm_policy(live.for_organisation(org)),
        previous_token_key=management_token_key_previous(settings),
        retention_limits=live.retention_limits,
        reach=lambda org: reach(live.for_organisation(org)),
        treatment_buffer=lambda org: live.for_organisation(org).treatment_buffer_minutes,
        video_gate=video_gate(uow, clock, live, readiness) if readiness else None,
    )


def planner_service(
    uow: UnitOfWork,
    clock: Clock,
    admin: AdminService,
    bookings: BookingService,
    live: LiveSettings,
) -> PlannerService:
    """Return the planner service with each organisation's live periods."""
    return PlannerService(
        uow,
        clock,
        admin,
        bookings,
        rebook_days=lambda org: live.for_organisation(org).planner_rebook_days,
        reminder_days=lambda org: live.for_organisation(org).planner_rebook_reminder_days,
        proposal_hours=lambda org: proposal_hours(live.for_organisation(org)),
        reach=lambda org: reach(live.for_organisation(org)),
    )


def pool_bookings(clock: Clock, live: LiveSettings) -> PoolBookings:
    """Return the pool side of booking with each organisation's wrap-up."""
    return PoolBookings(
        clock, treatment_buffer=lambda org: live.for_organisation(org).treatment_buffer_minutes
    )


def request_work(clock: Clock, live: LiveSettings) -> RequestWork:
    """Return the request work of the own queue with each organisation's lease and hours."""
    return RequestWork(
        pool_bookings(clock, live),
        lease_minutes=lambda org: live.for_organisation(org).assignment_start_lease_minutes,
        unresolved_hours=lambda org: live.for_organisation(org).request_unresolved_hours,
    )


def immediate_requests(uow: UnitOfWork, clock: Clock, live: LiveSettings) -> ImmediateRequests:
    """Return immediate intake for participants with each organisation's live rules (step 7)."""
    return ImmediateRequests(
        uow,
        clock,
        pool_bookings(clock, live),
        lookahead_minutes=lambda org: (
            live.for_organisation(org).on_demand_admission_lookahead_minutes
        ),
        unresolved_hours=lambda org: live.for_organisation(org).request_unresolved_hours,
        phone_region=lambda org: live.for_organisation(org).phone_default_region,
    )


def request_queue(
    uow: UnitOfWork,
    clock: Clock,
    admin: AdminService,
    live: LiveSettings,
    keys: tuple[bytes, bytes | None],
) -> RequestQueue:
    """Return immediate work in the own queue with each organisation's lease (step 7)."""
    return RequestQueue(
        uow,
        clock,
        admin,
        pool_bookings(clock, live),
        keys[0],
        keys[1],
        lease_minutes=lambda org: live.for_organisation(org).assignment_start_lease_minutes,
    )


def request_watch(uow: UnitOfWork, clock: Clock, live: LiveSettings) -> RequestWatch:
    """Return the watchdog round of requests with each organisation's hours and period."""
    return RequestWatch(
        uow,
        clock,
        lambda org: live.for_organisation(org).request_unresolved_hours,
        live.retention_limits,
    )


def request_services(
    uow: UnitOfWork,
    clock: Clock,
    admin: AdminService,
    live: LiveSettings,
    keys: tuple[bytes, bytes | None],
) -> tuple[ImmediateRequests, RequestQueue]:
    """Return immediate intake and immediate work in the own queue (ADR 0121 step 7)."""
    return immediate_requests(uow, clock, live), request_queue(uow, clock, admin, live, keys)


def staff_screen_names(uow: UnitOfWork, clock: Clock, settings: Settings) -> StaffScreenNames:
    """Return the screen names of staff, found by the pseudonym of a claim (ADR 0123 step 5c)."""
    return StaffScreenNames(uow, clock, agent_pseudonym_keys(settings))
