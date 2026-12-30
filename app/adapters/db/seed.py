"""Demo configuration: two organisations with one group each, with weekday opening hours.

``demo`` is the organisation of the development test admins; ``andere`` exists so that every
role can be tested against an organisation and group that are *not* theirs (ADR 0014).
An empty holiday calendar ``nationaal`` is ready for the superuser to fill (ADR 0025); no
organisation has chosen it, so it changes no opening hours.

The demo group is switched on for embedding and the demo organisation allows
``DEMO_WIDGET_HOST`` (ADR 0035): the end-to-end host page (``e2e/host/``) runs there. A
localhost origin is refused in the admin portal of a production installation; seed-demo is
for development and CI only.

``seed_closure_examples`` adds what the closure pages need (ADR 0037): a team that is closed
now (with an image, CL-3), a team with a planned closure (without one) and a booking on hold.
It also adds, per e2e browser, the two confirmed bookings of the participant's journey
(trial call, join link and the call, ADR 0071, 0075, 0076) in a team with a video host, so
the journey spec can play the call with the simulator. Development and test only; the e2e
pages of CL-2 are these. On the demo team's next weekday it adds bookings awaiting
confirmation (ADR 0056), one awaiting a new time (ADR 0057) and a confirmed one, so the agenda
of that day (``demo_agenda``) shows every action a planner has on a booking, whatever the date.

``seed_flow_examples`` adds what the flow pages need (ADR 0121 step 2d): two skills, a counted
pool and draft flows, one of them in a service of its own with a subject; the same command
that writes the closure examples (``seed-closures``) calls it and merges its paths into the
same fixture file.

Used by ``python -m app.cli seed-demo`` and by tests. Idempotent: existing groups are left
untouched.
"""

import struct
import zlib
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.crypto import SecretBox
from app.adapters.db.models import (
    GroupRow,
    HolidayCalendarRow,
    OrganisationOriginRow,
    OrganisationRow,
    ReminderRuleRow,
    ScheduleRuleRow,
)
from app.adapters.db.seed_usage import usage_example_cells
from app.adapters.db.service_flows import ensure_default_flows_in
from app.adapters.db.uow import SqlUnitOfWork, locked_session
from app.domain.alert_model import AlertChannelKind, AlertTarget
from app.domain.alert_recipients import new_question
from app.domain.authorization import Scope
from app.domain.booking import Booking, BookingStatus, ChangeReason, Contact, Slot
from app.domain.capacity import CapacityPool, PoolMode
from app.domain.closure import Closure
from app.domain.contact_center import ContactCenterKind, ContactCenterTaskRef, TaskKind
from app.domain.contacts import ContactBlock, ContactKind, ContactOption
from app.domain.form_fields import Classification, FieldDefinition, FieldType, FormDefinition
from app.domain.held_changes import (
    ApprovalMode,
    HeldChange,
    HeldKind,
    HeldRequest,
    Line,
    new_stop_link,
    stop_token,
)
from app.domain.images import ImageFile, ImageText
from app.domain.ports import Transaction
from app.domain.reschedule_proposal import HeldProposal
from app.domain.routing import GroupRouting, Subject
from app.domain.scheduling import (
    Group,
    Offer,
    PhoneMode,
    ScheduleOverride,
    ScheduleRule,
    TimeWindow,
)
from app.domain.service_flows import (
    CompletionPolicy,
    DispatchKind,
    FlowRevision,
    FlowState,
    HandlingAction,
    IntakeMode,
    InteractionKind,
    ServiceFlow,
)
from app.domain.skills import Skill
from app.domain.tokens import derive_token, hash_token, new_token_salt

DEMO_SLUG = "demo"
OTHER_ORGANISATION_SLUG = "andere"
OTHER_GROUP_SLUG = "andere-team"
DEMO_WINDOWS = ((time(9), time(12)), (time(13), time(17)))
DEMO_CAPACITY = 2
DEMO_CALENDAR_SLUG = "nationaal"
DEMO_WIDGET_HOST = "http://localhost:8001"
CLOSED_GROUP_SLUG = "demo-gesloten"
PLANNED_GROUP_SLUG = "demo-gepland"
JOURNEY_GROUP_SLUG = "demo-reis"
CALL_GROUP_SLUG = "demo-gesprek"
"""The team that chose the call page of its own (``join_client = embedded``, ADR 0123 step 6a): the
call page's browser specs open its booking, while the journey team keeps the redirect."""
CHAT_TASK_PREFIX = "seed-conversation-"
"""The start of the id of the conversation task of the seeded booking whose call page has a chat
(ADR 0123 step 7c). The id is made unique per seeding by the booking's reference (a task is found by
its id, and a reseed must not leave two bookings with one), no platform holds it, and the
end-to-end specs stub what the page sends."""
ALERT_RECIPIENT = "beheer@example.org"
"""The recipient of the platform's alerts whose confirm page the page checks open."""
HELD_PROPOSER = "example"
"""Who proposed the example heavy change; no login has this subject."""
JOURNEY_HOST = "proefhost@example.org"
"""Video host of the journey team: a made-up address, so the team offers video and the trial
call without a Webex Service App; the simulator stands in for Webex."""
BROWSERS = ("chromium", "firefox", "webkit")
"""The e2e browsers (``e2e/playwright.config.ts``); each runs the journey on its own bookings."""
JOURNEY_CALL_IN = timedelta(minutes=10)
"""The journey's call starts this long after seeding: its join page is open at once (it opens
15 minutes before the start) and stays open until half an hour after the end."""
PENDING_TIMES = (time(11), time(11, 30), time(13), time(13, 30))
"""Local times of the example bookings awaiting confirmation: one for the page checks and one
per browser of the e2e keyboard flow, each in its own slot."""
CONFIRMED_TIME = time(10)
"""Local time of the confirmed example booking on the same day: besides moving and cancelling
it, a planner may propose or ask for a new time (ADR 0044, 0057), which a booking awaiting
confirmation does not offer. No e2e flow changes it."""
FIRST_WEEKEND_DAY = 5
"""``date.weekday()`` of Saturday: the demo team works on weekdays only."""
EXAMPLE_NOTICES = {
    "nl": "Door een storing in ons systeem kunnen wij u nu niet te woord staan.\n"
    "Wij werken aan een oplossing.",
    "en": "Because of a failure in our system we cannot speak to you right now.\n"
    "We are working on a solution.",
}
EXAMPLE_HEADINGS = {"nl": "Storing bij het loket", "en": "Outage at the desk"}
EXAMPLE_IMAGE_TEXT = ImageText({"nl": "Pictogram van een storing", "en": "Outage pictogram"})
EXAMPLE_CONTACTS = ContactBlock(
    (
        ContactOption.create(
            ContactKind.PHONE,
            "012 345 6789",
            labels={"nl": "Bel ons", "en": "Call us"},
            hours={
                "nl": "Maandag tot en met vrijdag, 9:00 tot 17:00",
                "en": "Weekdays, 9:00 to 17:00",
            },
        ),
        ContactOption.create(ContactKind.WEBSITE, "https://www.example.org/contact"),
        ContactOption.create(
            ContactKind.ADDRESS, "Kantoor\nVoorbeeldstraat 1\n1234 AB Voorbeeldstad"
        ),
    )
)
# A made-up participant: the booking on hold exists only in development and test databases.
EXAMPLE_PARTICIPANT = Contact.create(
    first_name="Voorbeeld",
    last_name="Deelnemer",
    email="deelnemer@example.org",
    phone=None,
    phone_mode=PhoneMode.OPTIONAL,
)


@dataclass(frozen=True)
class JourneyExample:
    """The participant's journey for one e2e browser: two confirmed bookings in the journey team.

    Attributes:
        trial_page: The trial call page of a booking tomorrow or later, so the trial call is
            available for the whole run.
        trial_booking: The admin booking page of that booking (simulator, timeline).
        call_page: The join page of a booking that starts in ``JOURNEY_CALL_IN``, so the join
            page is open for the whole run.
        call_booking: The admin booking page of that booking.
        call_agenda: The group's agenda on the day the call starts in the group's time zone.
            Not "today": seeded in the last ten minutes of the day, the call is on tomorrow's
            agenda, and a run that crosses midnight would otherwise look at the wrong day.
    """

    trial_page: str
    trial_booking: str
    call_page: str
    call_booking: str
    call_agenda: str


@dataclass(frozen=True)
class ClosureExamples:
    """Paths of the example closure pages, for the e2e page list.

    Attributes:
        closed_group: The group page of a team that is closed now.
        planned_closure: The closure page of a team whose closure is still to come.
        suspended_booking: The management page of a booking on hold (a new link each run).
        pending_confirm: The confirm page of a demo booking that awaits confirmation
            (ADR 0056), for the page checks; never confirmed by them.
        correct_details: The page where that booking's participant corrects their details
            (ADR 0056 point 10), for the page checks; never sent by them.
        pending_flow_chromium: Another such confirm page, which the keyboard flow confirms in
            Chromium; the flow runs in each browser, and each confirms its own booking.
        pending_flow_firefox: The same for Firefox.
        pending_flow_webkit: The same for WebKit.
        proposal_page: The page where a participant takes a proposed new time (ADR 0057), of
            a booking awaiting a new time with an open proposal; never confirmed by the checks.
        call_page: The call page of a confirmed booking that starts in two hours (ADR 0123
            step 4b), reached through its emailed link; the checks never join it. Its team
            chose the call page of its own (step 6a), as the page answers only for such a team.
        call_chat_page: The call page of a second confirmed booking of that team, whose task is a
            conversation, so its page has the chat beside the call (ADR 0123 step 7c). No contact
            center holds the task: the end-to-end specs stub what the page asks of our server.
        test_call_page: The test call of that booking (ADR 0136): the link that opens it through
            the emailed token, which lands on the test call's page in the call page's team. The
            instruction on that page comes from ``seed_instruction``; ``seed-closures`` writes both.
        trial_page: The trial call page of that booking. It shows the page's "not available
            for this appointment" state; its other states are covered by the API tests.
        journeys: The participant's journey per e2e browser (``BROWSERS``), new each run.
        demo_agenda: The demo group's agenda on the day of the bookings awaiting
            confirmation (the next weekday): a day with slots and rows, for the page checks.
    """

    closed_group: str
    planned_closure: str
    suspended_booking: str
    pending_confirm: str
    correct_details: str
    pending_flow_chromium: str
    pending_flow_firefox: str
    pending_flow_webkit: str
    proposal_page: str
    call_page: str
    call_chat_page: str
    test_call_page: str
    trial_page: str
    journeys: dict[str, JourneyExample]
    demo_agenda: str


@dataclass(frozen=True)
class FlowExamples:
    """Paths of the example skills, pool and flows of the demo organisation (ADR 0121 step 2d).

    Attributes:
        skill_edit: The edit page of the seeded skill ``general-advice`` (ADR 0121 step 2c).
        skill_archive: Its archive page.
        pool_edit: The edit page of the seeded counted pool ``advice``.
        pool_archive: Its archive page.
        pool_staffing: The staffing page of that pool (ADR 0122 step 4): zone, week, shortfalls.
        pool_exceptions: Its exceptions page.
        pool_block_edit: The change form of its seeded weekly block.
        pool_block_split: The split form of that block.
        pool_exception_edit: The change form of its seeded exception.
        flow_subject: The page that chooses the extra skills of the subject of the draft flow
            ``subject-review`` of the service ``demo-flows``.
    """

    skill_edit: str
    skill_archive: str
    pool_edit: str
    pool_archive: str
    pool_staffing: str
    pool_exceptions: str
    pool_block_edit: str
    pool_block_split: str
    pool_exception_edit: str
    flow_subject: str


async def seed_demo(engine: AsyncEngine) -> bool:
    """Create the demo organisations and groups; return ``False`` if they already exist."""
    created = await _seed_group(
        engine, DEMO_SLUG, "Demo-acme", DEMO_SLUG, "Demo: videogesprek", embed=True
    )
    await _seed_group(
        engine, OTHER_ORGANISATION_SLUG, "Andere acme", OTHER_GROUP_SLUG, "Andere: team"
    )
    await _seed_calendar(engine)
    if created:
        await _seed_form(engine)
    return created


DEMO_FORM_FIELDS = (
    FieldDefinition.create(
        key="onderwerp",
        type=FieldType.CHOICE,
        labels={"nl": "Waar gaat uw vraag over?", "en": "What is your question about?"},
        hints={"nl": "Dan bereidt de medewerker zich voor.", "en": "So the agent can prepare."},
        options=("algemeen", "aanvraag", "anders"),
        option_labels={
            "algemeen": {"nl": "Algemene vraag", "en": "General question"},
            "aanvraag": {"nl": "Aanvraag", "en": "Request"},
            "anders": {"nl": "Iets anders", "en": "Something else"},
        },
        classification=Classification.NOT_PII,
    ),
    FieldDefinition.create(
        key="tolk",
        type=FieldType.CHECKBOX,
        labels={"nl": "Ik wil graag een tolk", "en": "I would like an interpreter"},
    ),
)
"""Two optional example fields on the demo group's form (ADR 0055), so the demo and the
accessibility checks show a choice list and a checkbox."""


async def _seed_form(engine: AsyncEngine) -> None:
    """Give the new demo group its example form fields."""
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        group = await seeded_group(tx, DEMO_SLUG)
        await tx.save_form(group.id, FormDefinition(2, DEMO_FORM_FIELDS))


async def _seed_calendar(engine: AsyncEngine) -> None:
    """Create the empty demo holiday calendar unless it exists."""
    async with locked_session(engine) as session:
        existing = await session.scalar(
            select(HolidayCalendarRow.id).where(HolidayCalendarRow.slug == DEMO_CALENDAR_SLUG)
        )
        if existing is None:
            session.add(HolidayCalendarRow(slug=DEMO_CALENDAR_SLUG, name="Nationale feestdagen"))


async def seed_closure_examples(
    engine: AsyncEngine, now: datetime, token_key: bytes, *, chat: bool = True
) -> ClosureExamples:
    """Add a closed team, a planned closure and a booking on hold to the demo organisation.

    Needs ``seed_demo`` first. The teams and closures are created once; every run adds a new
    booking on hold, because only the run that creates a management link can know it.

    Args:
        engine: The database.
        now: The current time; the closed team closed a day earlier.
        token_key: The key that derives management links (ADR 0011).
        chat: Whether to add the booking whose task is a conversation (``call_chat_page``, for
            the end-to-end stack). The upgrade fixture leaves it out: it stands for what an
            earlier image holds, and none holds a conversation task (migration 0116 refuses to
            go back past one). Without it ``call_chat_page`` is empty.
    """
    created = await _seed_group(
        engine, DEMO_SLUG, "Demo-acme", CLOSED_GROUP_SLUG, "Demo: tijdelijk gesloten"
    )
    planned = await _seed_group(
        engine, DEMO_SLUG, "Demo-acme", PLANNED_GROUP_SLUG, "Demo: sluiting gepland"
    )
    await _seed_group(
        engine,
        DEMO_SLUG,
        "Demo-acme",
        JOURNEY_GROUP_SLUG,
        "Demo: reis van de deelnemer",
        video_host=JOURNEY_HOST,
    )
    await _seed_group(
        engine,
        DEMO_SLUG,
        "Demo-acme",
        CALL_GROUP_SLUG,
        "Demo: gesprek in de eigen pagina",
        video_host=JOURNEY_HOST,
        join_client="embedded",
    )
    uow = SqlUnitOfWork(engine)
    async with uow.locked() as tx:
        closed_group = await seeded_group(tx, CLOSED_GROUP_SLUG)
        if created:
            start = local_time(closed_group, now, -1, time(8))
            stored = await tx.add_closure(_example_closure(closed_group, start, None, now))
            image = ImageFile.from_upload(_example_png())
            await tx.save_closure_image(stored.id or 0, EXAMPLE_IMAGE_TEXT, image)
        if planned:
            group = await seeded_group(tx, PLANNED_GROUP_SLUG)
            start = local_time(group, now, 14, time(8))
            await tx.add_closure(_example_closure(group, start, start + timedelta(days=2), now))
        (closure,) = await tx.get_closures(closed_group.id, now)
        token = await _suspended_booking(tx, closed_group, closure, now, token_key)
        demo = await seeded_group(tx, DEMO_SLUG)
        if created:
            await tx.add_usage_cells(usage_example_cells(demo.organisation_id, demo.id, now))
        demo_day = _next_weekday(demo, now)
        await store_example_booking(
            tx,
            demo,
            _at(demo, demo_day, CONFIRMED_TIME),
            now,
            token_key,
            status=BookingStatus.CONFIRMED,
        )
        pending = [
            await _pending_booking(tx, demo, demo_day, now, token_key, at) for at in PENDING_TIMES
        ]
        proposed = await _proposed_booking(tx, demo, demo_day, now, token_key)
        journey_group = await seeded_group(tx, JOURNEY_GROUP_SLUG)
        journeys = {
            browser: await _journey(tx, journey_group, now, token_key) for browser in BROWSERS
        }
        call_group = await seeded_group(tx, CALL_GROUP_SLUG)
        call_token, _ = await store_example_booking(
            tx,
            call_group,
            # Its own start, so no count of the journey's bookings at their time changes.
            now + JOURNEY_CALL_IN + timedelta(hours=2),
            now,
            token_key,
            status=BookingStatus.CONFIRMED,
        )
        chat_page = ""
        if chat:
            chat_token, chat_booking = await store_example_booking(
                tx,
                call_group,
                now + JOURNEY_CALL_IN + timedelta(hours=3),
                now,
                token_key,
                status=BookingStatus.CONFIRMED,
            )
            await tx.save_task(
                chat_booking.id or 0,
                ContactCenterTaskRef(
                    f"{CHAT_TASK_PREFIX}{chat_booking.public_ref}",
                    ContactCenterKind.WEBEX_CC,
                    TaskKind.CONVERSATION,
                ),
            )
            chat_page = f"/b/{chat_token}/call"
    return ClosureExamples(
        closed_group=f"/g/{CLOSED_GROUP_SLUG}",
        planned_closure=f"/g/{PLANNED_GROUP_SLUG}/closure",
        suspended_booking=f"/b/{token}",
        pending_confirm=f"/b/{pending[0]}/confirm",
        correct_details=f"/b/{pending[0]}/details",
        pending_flow_chromium=f"/b/{pending[1]}/confirm",
        pending_flow_firefox=f"/b/{pending[2]}/confirm",
        pending_flow_webkit=f"/b/{pending[3]}/confirm",
        proposal_page=f"/b/{proposed}/proposal",
        call_page=f"/b/{call_token}/call",
        call_chat_page=chat_page,
        test_call_page=f"/b/{call_token}/test/go",
        trial_page=f"/b/{token}/test",
        journeys=journeys,
        demo_agenda=_agenda_path(demo, demo_day),
    )


async def seed_alert_question(engine: AsyncEngine, now: datetime) -> str:
    """Ask an example recipient of the platform's alerts; return the token of its link (ADR 0162).

    The recipient is created once; every run asks it anew, because only the run that makes a
    link can know it.
    """
    async with SqlUnitOfWork(engine).locked() as tx:
        targets = await tx.alert_targets_of(None)
        target = next((t for t in targets if t.address == ALERT_RECIPIENT), None)
        if target is None:
            new = AlertTarget(None, None, AlertChannelKind.EMAIL, ALERT_RECIPIENT, "outage")
            target = replace(new, id=await tx.add_alert_target(new))
        asked, token = new_question(target, now)
        await tx.save_alert_question(asked)
    return token


async def seed_held_change(
    engine: AsyncEngine, box: SecretBox | None, key: bytes, now: datetime
) -> str:
    """Hold an example heavy change; return the token of its stop link (ADR 0162 step 4).

    Every run replaces the example of the run before. It names a destination that does not exist,
    so carrying it out changes nothing.

    Args:
        engine: The database.
        box: What seals the request; without one the example shows no details.
        key: The key the stop links are made with.
        now: When it was proposed.
    """
    salt, token_hash = new_stop_link((key,))
    lines = (Line("admin.approvals.line.destination", "Voorbeeld"),)
    request = HeldRequest("/admin/logging/0/delete", "", lines)
    async with SqlUnitOfWork(engine, box).locked() as tx:
        for known in await tx.held_changes():
            if known.proposer == HELD_PROPOSER and known.id is not None:
                await tx.delete_held_change(known.id)
        await tx.add_held_change(
            HeldChange(
                None,
                HeldKind.LOG_DESTINATION_DELETE,
                DEMO_SLUG,
                ApprovalMode.ONE_ADMINISTRATOR,
                timedelta(hours=24),
                HELD_PROPOSER,
                now,
                salt,
                token_hash,
                request=request if box else None,
            )
        )
    return stop_token((key,), salt, token_hash)


async def seed_flow_examples(engine: AsyncEngine) -> FlowExamples:
    """Add the demo organisation's skills, counted pool and draft flows; return their pages.

    Needs ``seed_demo`` first. Idempotent: what exists is kept, so every run returns the same
    paths. The page checks of the flows (``e2e/pages.json``) name them in braces.

    Args:
        engine: The database.
    """
    await _seed_group(engine, DEMO_SLUG, "Demo-acme", FLOW_GROUP_SLUG, "Demo: flows")
    async with SqlUnitOfWork(engine).locked() as tx:
        demo = await seeded_group(tx, DEMO_SLUG)
        ids = await _flow_examples(tx, demo)
        await _subject_flow_example(tx, await seeded_group(tx, FLOW_GROUP_SLUG), ids)
    pool_path = f"/admin/organisations/{DEMO_SLUG}/capacity/{ids.pool}"
    return FlowExamples(
        skill_edit=f"/admin/organisations/{DEMO_SLUG}/skills/{ids.general}",
        skill_archive=f"/admin/organisations/{DEMO_SLUG}/skills/{ids.general}/archive",
        pool_edit=f"/admin/organisations/{DEMO_SLUG}/capacity/{ids.pool}",
        pool_archive=f"/admin/organisations/{DEMO_SLUG}/capacity/{ids.pool}/archive",
        pool_staffing=f"{pool_path}/staffing",
        pool_exceptions=f"{pool_path}/exceptions",
        pool_block_edit=f"{pool_path}/staffing/{ids.rule}",
        pool_block_split=f"{pool_path}/staffing/{ids.rule}/split",
        pool_exception_edit=f"{pool_path}/exceptions/{ids.override}",
        flow_subject=(
            f"/admin/groups/{FLOW_GROUP_SLUG}/flows/{FLOW_EXAMPLE_SUBJECT_FLOW}"
            f"/subjects/{FLOW_EXAMPLE_SUBJECT}"
        ),
    )


FLOW_EXAMPLE_SKILLS = (
    ("general-advice", "Algemeen advies", "General advice"),
    ("language-en", "Engels", "English"),
)
"""The two skills of the demo organisation (ADR 0121 step 2d), the first guaranteed by the pool."""
FLOW_EXAMPLE_POOL = "advice"
"""Code of the demo organisation's counted pool."""
FLOW_EXAMPLE_FLOW = "document-review"
"""Code of the demo service's draft flow: no conversation, on that pool."""
FLOW_GROUP_SLUG = "demo-flows"
"""The service whose draft flow offers a subject with an extra skill (``flow_subject``)."""
FLOW_EXAMPLE_SUBJECT_FLOW = "subject-review"
"""Code of that draft flow."""
FLOW_EXAMPLE_SUBJECT = "aanvraag"
"""Code of the subject it offers; its extra skill is the second of ``FLOW_EXAMPLE_SKILLS``."""


@dataclass(frozen=True)
class _FlowIds:
    """The ids the flow examples are built on, read back from the database."""

    general: int
    english: int
    pool: int
    rule: int
    override: int


async def _flow_examples(tx: Transaction, demo: Group) -> _FlowIds:
    """Add the demo organisation's skills, counted pool and draft flow once; return their ids.

    The ids of ``general-advice`` and of the pool ``advice`` serve the stable pages of the e2e
    list (they are numbers, so they are read back here instead of being assumed). Idempotent:
    what exists is kept.
    """
    everything = Scope(everything=True)
    skills = {s.code: s for s in await tx.list_skills(everything, demo.organisation_id)}
    for code, nl, en in FLOW_EXAMPLE_SKILLS:
        if code not in skills:
            skills[code] = await tx.save_skill(
                everything, Skill(None, demo.organisation_id, code, {"nl": nl, "en": en})
            )
    general = skills[FLOW_EXAMPLE_SKILLS[0][0]]
    pools = {
        p.code: p for p in await tx.list_capacity_pools(everything, demo.organisation_id) if p.code
    }
    if FLOW_EXAMPLE_POOL not in pools:
        pools[FLOW_EXAMPLE_POOL] = await tx.save_capacity_pool(
            everything,
            CapacityPool(
                None,
                demo.organisation_id,
                "Advies",
                PoolMode.COUNTED,
                frozenset({general.id or 0}),
                code=FLOW_EXAMPLE_POOL,
            ),
        )
    pool = pools[FLOW_EXAMPLE_POOL]
    rule, override = await _pool_staffing_example(tx, pool.id or 0)
    existing = {f.code for f in await tx.list_service_flows(everything, demo.id)}
    if FLOW_EXAMPLE_FLOW not in existing:
        revision = FlowRevision(
            flow_id=None,
            revision=1,
            labels={"nl": "Documentcontrole", "en": "Document review"},
            intake_modes=frozenset({IntakeMode.APPOINTMENT}),
            interaction_kind=InteractionKind.NONE,
            duration_minutes=30,
            capacity_pool_id=pool.id,
            required_skill_ids=frozenset(),
            subject_skill_ids={},
            dispatch=DispatchKind.OWN_QUEUE,
            handling_action=HandlingAction.VIEW_REQUEST,
            completion=CompletionPolicy.OPERATOR,
        )
        flow = ServiceFlow(
            None, demo.id, FLOW_EXAMPLE_FLOW, FlowState.DRAFT, frozenset(), None, revision
        )
        await tx.save_draft(everything, flow)
    english = skills[FLOW_EXAMPLE_SKILLS[1][0]].id or 0
    return _FlowIds(general.id or 0, english, pool.id or 0, rule, override)


async def _pool_staffing_example(tx: Transaction, pool_id: int) -> tuple[int, int]:
    """Give the example pool a time zone, a weekly block and a closed day once; return the ids.

    The staffing pages of the pool (ADR 0122 step 4) are checked with something on them. The
    exception lies a month ahead of the day the seed runs; it is read back when it exists.
    """
    everything = Scope(everything=True)
    if await tx.get_pool_staffing(everything, pool_id) is None:
        await tx.set_pool_timezone(everything, pool_id, "Europe/Amsterdam")
        block = TimeWindow(time(9), time(12), 2, "Balie", Offer.BOTH)
        await tx.add_pool_rule(everything, pool_id, ScheduleRule(0, block))
        closed = ScheduleOverride(date.today() + timedelta(days=30), None)
        await tx.add_pool_override(everything, pool_id, closed)
    staffing = await tx.get_pool_staffing(everything, pool_id)
    if staffing is None or not staffing.rules or not staffing.overrides:
        raise ValueError("the example pool has no staffing to point the page checks at")
    return staffing.rules[0].id or 0, staffing.overrides[0].id or 0


async def _subject_flow_example(tx: Transaction, group: Group, ids: _FlowIds) -> None:
    """Give ``group`` a subject and a draft flow that offers it with an extra skill, once."""
    everything = Scope(everything=True)
    if FLOW_EXAMPLE_SUBJECT_FLOW in {
        f.code for f in await tx.list_service_flows(everything, group.id)
    }:
        return
    await tx.save_group_routing(
        group.id,
        GroupRouting(
            subjects=(Subject.create(FLOW_EXAMPLE_SUBJECT, {"nl": "Aanvraag", "en": "Request"}),)
        ),
    )
    revision = FlowRevision(
        flow_id=None,
        revision=1,
        labels={"nl": "Aanvraagcontrole", "en": "Request review"},
        intake_modes=frozenset({IntakeMode.APPOINTMENT}),
        interaction_kind=InteractionKind.NONE,
        duration_minutes=30,
        capacity_pool_id=ids.pool,
        required_skill_ids=frozenset(),
        subject_skill_ids={FLOW_EXAMPLE_SUBJECT: frozenset({ids.english})},
        dispatch=DispatchKind.OWN_QUEUE,
        handling_action=HandlingAction.VIEW_REQUEST,
        completion=CompletionPolicy.OPERATOR,
    )
    await tx.save_draft(
        everything,
        ServiceFlow(
            None, group.id, FLOW_EXAMPLE_SUBJECT_FLOW, FlowState.DRAFT, frozenset(), None, revision
        ),
    )


def _example_png(size: int = 96) -> bytes:
    """Return a square PNG in the NL Design System link blue, for the example closure page."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = struct.pack(">I", zlib.crc32(kind + data))
        return struct.pack(">I", len(data)) + kind + data + crc

    rows = (b"\x00" + b"\x01\x68\x9b" * size) * size
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def local_time(group: Group, now: datetime, days: int, at: time) -> datetime:
    """Return ``at`` on the day ``days`` after today in the group's time zone, in UTC."""
    return _at(group, group.today(now) + timedelta(days=days), at)


def _at(group: Group, day: date, at: time) -> datetime:
    """Return ``at`` on the local calendar ``day`` in the group's time zone, in UTC."""
    return datetime.combine(day, at, tzinfo=group.tz).astimezone(UTC)


def _next_weekday(group: Group, now: datetime) -> date:
    """Return the next weekday (tomorrow at the earliest) in the group's time zone.

    It counts local calendar days from ``Group.today``: counting days of 24 hours from ``now``
    would land on Sunday when the clocks go forward that weekend.
    """
    day = group.today(now) + timedelta(days=1)
    while day.weekday() >= FIRST_WEEKEND_DAY:
        day += timedelta(days=1)
    return day


def _agenda_path(group: Group, day: date) -> str:
    """Return the admin path of the group's agenda on the local calendar ``day``."""
    return f"/admin/groups/{group.slug}/agenda?day={day}"


async def _slot(tx: Transaction, group: Group, start: datetime, end: datetime) -> int:
    """Return the id of the group's slot at ``start``, creating it when there is none."""
    slot = await tx.get_slot(group.id, start) or await tx.add_slot(
        Slot(None, group.id, start, end, DEMO_CAPACITY)
    )
    if slot.id is None:
        raise ValueError("the slot must be stored")
    return slot.id


async def store_example_booking(
    tx: Transaction,
    group: Group,
    start: datetime,
    now: datetime,
    token_key: bytes,
    *,
    status: BookingStatus,
    confirm_by: datetime | None = None,
) -> tuple[str, Booking]:
    """Store an example booking of the made-up participant at ``start``; return its token and it.

    Each booking gets its own address, the made-up participant's with part of the salt, so
    repeated seeds stay under the address limit (ADR 0066) when an e2e flow moves or rebooks one.
    """
    end = start + timedelta(minutes=group.slot_minutes)
    salt = new_token_salt()
    token = derive_token(token_key, salt)
    local, _, domain = EXAMPLE_PARTICIPANT.email.partition("@")
    booking = await tx.add_booking(
        Booking(
            id=None,
            group_id=group.id,
            slot_id=await _slot(tx, group, start, end),
            start=start,
            end=end,
            status=status,
            contact=replace(EXAMPLE_PARTICIPANT, email=f"{local}-{salt[:8].lower()}@{domain}"),
            locale="nl",
            token_hash=hash_token(token),
            created_at=now,
            token_salt=salt,
            confirm_by=confirm_by,
        )
    )
    return token, booking


async def _journey(
    tx: Transaction, group: Group, now: datetime, token_key: bytes
) -> JourneyExample:
    """Store the journey's two confirmed bookings and return their pages."""
    confirmed = BookingStatus.CONFIRMED
    trial_token, trial = await store_example_booking(
        tx, group, _at(group, _next_weekday(group, now), time(15)), now, token_key, status=confirmed
    )
    call_token, call = await store_example_booking(
        tx, group, now + JOURNEY_CALL_IN, now, token_key, status=confirmed
    )
    admin = f"/admin/groups/{group.slug}/bookings"
    return JourneyExample(
        trial_page=f"/b/{trial_token}/test",
        trial_booking=f"{admin}/{trial.id}",
        call_page=f"/b/{call_token}/join",
        call_booking=f"{admin}/{call.id}",
        call_agenda=_agenda_path(group, group.today(call.start)),
    )


async def seed_group(
    engine: AsyncEngine,
    organisation_slug: str,
    organisation_name: str,
    slug: str,
    name: str,
    *,
    video_host: str | None = None,
) -> bool:
    """Create a group open on weekdays, and its organisation if needed; skip if it exists.

    The public home of ``_seed_group`` for the seeds that live in other modules.
    """
    return await _seed_group(
        engine, organisation_slug, organisation_name, slug, name, video_host=video_host
    )


async def seeded_group(tx: Transaction, slug: str) -> Group:
    """Return the seeded group ``slug``."""
    group = await tx.get_group(slug)
    if group is None:
        raise LookupError(slug)
    return group


def _example_closure(
    group: Group, starts_at: datetime, ends_at: datetime | None, now: datetime
) -> Closure:
    """Return the example closure of ``group`` with a heading and contact options."""
    return Closure(
        None, group.id, starts_at, ends_at, EXAMPLE_NOTICES, now, EXAMPLE_HEADINGS, EXAMPLE_CONTACTS
    )


async def _suspended_booking(
    tx: Transaction, group: Group, closure: Closure, now: datetime, token_key: bytes
) -> str:
    """Store a booking on hold by ``closure`` next week and return its management token."""
    if closure.id is None:
        raise ValueError("the closure must be stored")
    start = local_time(group, now, 7, time(10))
    token, booking = await store_example_booking(
        tx, group, start, now, token_key, status=BookingStatus.CONFIRMED
    )
    await tx.save_booking(booking.suspend(closure.id))
    return token


async def _pending_booking(
    tx: Transaction, group: Group, day: date, now: datetime, token_key: bytes, at: time
) -> str:
    """Store a demo booking that awaits confirmation (ADR 0056) and return its token.

    It lies on ``day`` at ``at`` and has a day to be confirmed.
    """
    token, _ = await store_example_booking(
        tx,
        group,
        _at(group, day, at),
        now,
        token_key,
        status=BookingStatus.PENDING_CONFIRMATION,
        confirm_by=now + timedelta(days=1),
    )
    return token


async def _proposed_booking(
    tx: Transaction, group: Group, day: date, now: datetime, token_key: bytes
) -> str:
    """Store a demo booking awaiting a new time with a proposal held for it (ADR 0057).

    It was on ``day`` at 14:00; 14:30 that day is proposed and held for two days.
    Return its token.
    """
    start = _at(group, day, time(14))
    token, booking = await store_example_booking(
        tx, group, start, now, token_key, status=BookingStatus.CONFIRMED
    )
    await tx.save_booking(
        booking.request_rebook(ChangeReason.STAFFING, start + timedelta(days=14), now)
    )
    new_start = start + timedelta(minutes=group.slot_minutes)
    new_end = new_start + timedelta(minutes=group.slot_minutes)
    await tx.add_proposal(
        HeldProposal(
            None,
            booking.id or 0,
            await _slot(tx, group, new_start, new_end),
            new_start,
            new_end,
            now + timedelta(days=2),
            now,
        )
    )
    return token


async def _seed_group(
    engine: AsyncEngine,
    organisation_slug: str,
    organisation_name: str,
    slug: str,
    name: str,
    *,
    embed: bool = False,
    video_host: str | None = None,
    join_client: str = "browser",
) -> bool:
    """Create a group open on weekdays, and its organisation if needed; skip if the group exists.

    With ``embed`` the group is switched on for the widget and the organisation allows
    ``DEMO_WIDGET_HOST`` (ADR 0035). With ``video_host`` the group offers video and the trial
    call on that host's behalf (ADR 0017, 0071). ``join_client`` is the group's way into the call.
    """
    async with locked_session(engine) as session:
        existing = await session.scalar(select(GroupRow.id).where(GroupRow.slug == slug))
        if existing is not None:
            return False
        organisation_id = await session.scalar(
            select(OrganisationRow.id).where(OrganisationRow.slug == organisation_slug)
        )
        if organisation_id is None:
            organisation = OrganisationRow(name=organisation_name, slug=organisation_slug)
            session.add(organisation)
            await session.flush()
            organisation_id = organisation.id
        group = GroupRow(
            organisation_id=organisation_id,
            name=name,
            slug=slug,
            timezone="Europe/Amsterdam",
            slot_minutes=30,
            min_notice_minutes=60,
            horizon_days=60,
            phone_mode="optional",
            dispatch_lead_minutes=5,
            embedding_enabled=embed,
            video_host_email=video_host,
            join_client=join_client,
        )
        session.add(group)
        if embed:
            session.add(
                OrganisationOriginRow(
                    organisation_id=organisation_id, origin=DEMO_WIDGET_HOST, position=0
                )
            )
        await session.flush()
        for weekday in range(5):
            for opens, closes in DEMO_WINDOWS:
                session.add(
                    ScheduleRuleRow(
                        group_id=group.id,
                        weekday=weekday,
                        opens=opens,
                        closes=closes,
                        capacity=DEMO_CAPACITY,
                    )
                )
        await session.flush()
        await ensure_default_flows_in(session, group.id)  # ADR 0121: the legacy pool and flows
        session.add(
            ReminderRuleRow(
                group_id=group.id, channel="email", minutes_before=24 * 60, enabled=True
            )
        )
    return True
