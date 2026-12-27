"""Agenda and booking timeline in the admin portal (ADR 0010)."""

from dataclasses import replace
from datetime import timedelta

import httpx
import pytest

from app.adapters.db.jobs import SqlJobQueue
from app.adapters.db.reports import HEALTH_REPORT, REGISTRATIONS_REPORT, ReportStore
from app.adapters.registrations import (
    Listing,
    ListingError,
    Reason,
    Registration,
    State,
    listing_to_report,
)
from app.adapters.webhook_selftest import Delivery, Outcome, deliveries_to_report
from app.config import Settings
from app.domain.activity_alert import CHANGES_ALERT, REVEALS_ALERT
from app.domain.admin import AdminService
from app.domain.authorization import Principal
from app.domain.booking import MeetingRef
from app.domain.calls import EventKind
from app.domain.entitlements import LoginClaims
from app.domain.event_context import bind_booking, bind_level, trace_scope
from app.domain.integration import IntegrationService
from app.domain.job_plan import JobType
from app.domain.participant_contact import CONTACT_VIEWED, PROOF_EVENT
from app.domain.ports import RequestRecord
from app.domain.request_log import RequestEvents
from app.domain.scheduling import DispatchFallback, DispatchKind
from app.domain.services import BookingService, ContactInput
from tests.fakes.identity import FakeIdentityProvider
from tests.support.admin_site import (
    AUDITOR,
    GROUP_ADMIN,
    ORG_ADMIN,
    OUTSIDER,
    SAME_ORIGIN,
    SUPER,
    Site,
    audit_log,
    post_form,
    running_site,
    set_settings,
    site_uow,
)
from tests.support.domain import ADA, FRIDAY_0900, TEST_TOKEN_KEY, book_confirmed
from tests.support.organisation_login import route_domain


async def _book_quietly(site: Site, slug: str, contact: ContactInput = ADA) -> int:
    """Book a slot and record nothing about its call."""
    receipt = await book_confirmed(
        BookingService(site_uow(site), site.clock, TEST_TOKEN_KEY, treatment_buffer=0),
        group_slug=slug,
        start=FRIDAY_0900,
        contact=contact,
        locale="nl",
    )
    return receipt.booking.id or 0


async def _book(site: Site, slug: str, contact: ContactInput = ADA) -> int:
    """Book a slot whose meeting was made and whose task then failed."""
    uow = site_uow(site)
    booking_id = await _book_quietly(site, slug, contact)
    integration = IntegrationService(uow, site.clock, AdminService(uow, site.clock))
    await integration.record(booking_id, EventKind.MEETING_CREATED)
    await integration.record(booking_id, EventKind.TASK_CREATED)
    await integration.record(booking_id, EventKind.TASK_FAILED, detail="ENTRY_POINT_NOT_FOUND")
    return booking_id


async def test_agenda_shows_the_day_with_status_in_words(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get("/admin/groups/demo/agenda?day=2026-01-02")).text

    assert "vrijdag 2 januari 2026" in text
    assert "<td>Ada" in text
    assert "Lovelace" not in text  # first name only
    assert "ada@example.org" not in text
    assert "Meeting klaar" in text
    assert "Taak mislukt" in text
    assert f'href="/admin/groups/demo/bookings/{booking_id}"' in text


async def test_timeline_lists_events_with_reason_codes(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert f"OP-{booking_id:06d}" in text
    assert "Videomeeting aangemaakt" in text
    assert "Taak in de wachtrij van het contactcenter gezet" in text
    assert "<code>ENTRY_POINT_NOT_FOUND</code>" in text


async def _record(site: Site, booking_id: int, kind: EventKind, detail: str = "") -> None:
    uow = site_uow(site)
    await IntegrationService(uow, site.clock, AdminService(uow, site.clock)).record(
        booking_id, kind, detail=detail
    )


async def test_a_followed_trial_link_without_an_entry_is_flagged(site: Site) -> None:
    """ADR 0076 step 2: the click is old enough and nobody entered the trial meeting."""
    booking_id = await _book(site, "demo")
    await _record(site, booking_id, EventKind.TRIAL_JOINED, "browser")
    site.clock.advance(timedelta(minutes=4))
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert "Link van het proefgesprek gevolgd, niemand kwam binnen" in text


async def test_the_flag_waits_for_the_organisations_period(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await _record(site, booking_id, EventKind.TRIAL_JOINED, "browser")
    site.clock.advance(timedelta(minutes=2))
    await site.login_as(ORG_ADMIN)
    url = f"/admin/groups/demo/bookings/{booking_id}"

    assert "niemand kwam binnen" not in (await site.client.get(url)).text

    saved = await post_form(
        site, "/admin/organisations/demo/settings/trial_entry_wait_minutes", {"value": "1"}
    )
    assert saved.status_code == 303
    await site.app.state.live_settings.refresh()

    assert "niemand kwam binnen" in (await site.client.get(url)).text


async def test_an_entry_into_the_trial_call_takes_the_flag_away(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await _record(site, booking_id, EventKind.TRIAL_JOINED, "browser")
    await _record(site, booking_id, EventKind.TRIAL_ENTERED)
    site.clock.advance(timedelta(minutes=10))
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert "niemand kwam binnen" not in text


async def test_the_journey_merges_events_jobs_and_requests(site: Site) -> None:
    """ADR 0076 step 3: one chronological list, a problem marked in words, not colour alone."""
    booking_id = await _book(site, "demo")
    await _record(site, booking_id, EventKind.MEETING_FAILED, "rejected_400")
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text
    journey = text.split('id="journey"')[1].split("</section>")[0]

    assert "Alle stappen" in text
    assert "Probleem" in journey
    assert "Alleen problemen" in journey


async def test_problems_only_hides_what_went_well(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await _record(site, booking_id, EventKind.MEETING_FAILED, "rejected_400")
    await _record(site, booking_id, EventKind.JOIN_PAGE_OPENED)
    await site.login_as(GROUP_ADMIN)
    url = f"/admin/groups/demo/bookings/{booking_id}"

    everything = (await site.client.get(url)).text.split('id="journey"')[1].split("</section>")[0]
    problems = (
        (await site.client.get(url, params={"journey": "problems"}))
        .text.split('id="journey"')[1]
        .split("</section>")[0]
    )

    assert "rejected_400" in problems
    assert "Deelnemer opende de deelnamepagina" not in problems
    assert "Deelnemer opende de deelnamepagina" in everything


async def test_problems_only_says_so_when_nothing_went_wrong(site: Site) -> None:
    booking_id = await _book_quietly(site, "demo")
    await site.login_as(GROUP_ADMIN)

    text = (
        await site.client.get(
            f"/admin/groups/demo/bookings/{booking_id}", params={"journey": "problems"}
        )
    ).text

    assert "Geen problemen in het verloop" in text


async def test_the_journey_shows_the_unanswered_trial_link_as_a_problem(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await _record(site, booking_id, EventKind.TRIAL_JOINED, "browser")
    site.clock.advance(timedelta(minutes=4))
    await site.login_as(GROUP_ADMIN)

    text = (
        await site.client.get(
            f"/admin/groups/demo/bookings/{booking_id}", params={"journey": "problems"}
        )
    ).text

    assert "Niemand kwam binnen in het proefgesprek" in text.split('id="journey"')[1]


async def test_the_booking_links_back_to_its_day_in_the_agenda(site: Site) -> None:
    """The admin shell's own ``back`` (the page itself) once replaced the page's link."""
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert '<a href="/admin/groups/demo/agenda?day=2026-01-02">Terug naar de agenda</a>' in text


async def test_a_failed_meeting_explains_what_to_check(site: Site) -> None:
    booking_id = await _book(site, "demo")
    uow = site_uow(site)
    integration = IntegrationService(uow, site.clock, AdminService(uow, site.clock))
    await integration.record(
        booking_id,
        EventKind.MEETING_FAILED,
        detail="rejected_400",
        message="timezone 'Europe/Amsterdam' and timezone offset in '+00:00' do not match",
    )
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert "Videomeeting aanmaken mislukt" in text
    assert "<code>rejected_400</code>" in text
    assert "Webex-host" in text  # the hint names the field to check
    # ADR 0065: Webex's own words, escaped, under the event.
    assert "Antwoord van Webex: timezone &#39;Europe/Amsterdam&#39;" in text


async def test_an_unknown_code_still_gets_a_hint(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}?lang=en")).text

    assert "<code>ENTRY_POINT_NOT_FOUND</code>" in text
    assert "Webex Contact Center did not accept the task" in text


async def test_a_booking_cannot_be_opened_through_another_groups_url(site: Site) -> None:
    other = await _book(site, "andere-team")
    await site.login_as(SUPER)

    response = await site.client.get(f"/admin/groups/demo/bookings/{other}")

    assert response.status_code == 404


async def test_a_group_admin_cannot_tell_another_groups_booking_from_an_unknown_id(
    site: Site,
) -> None:
    """Another group's id answers as an unknown one and leaves nothing in any audit log.

    The page once decided on the booking's own group: such an id was refused (403) where an
    unknown id was not found (404), and the refusal went into the other organisation's audit
    log in the prober's name.
    """
    other = await _book(site, "andere-team")
    await site.login_as(GROUP_ADMIN)
    before = await audit_log(site)

    taken = await site.client.get(f"/admin/groups/demo/bookings/{other}")
    unknown = await site.client.get(f"/admin/groups/demo/bookings/{other + 1000}")

    assert (taken.status_code, unknown.status_code) == (404, 404)
    assert taken.text == unknown.text
    assert await audit_log(site) == before


async def test_outsiders_see_neither_agenda_nor_timeline(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await site.login_as(OUTSIDER)

    agenda = await site.client.get("/admin/groups/demo/agenda")
    detail = await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")

    assert (agenda.status_code, detail.status_code) == (403, 403)


async def test_an_invalid_day_falls_back_to_today(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)

    response = await site.client.get("/admin/groups/demo/agenda?day=not-a-date")

    assert response.status_code == 200


async def test_integrations_page_shows_status_without_secrets(site: Site) -> None:
    await site.login_as(SUPER)

    text = (await site.client.get("/admin/integrations")).text

    assert "Koppelingen" in text
    assert "/webhooks/webex" in text
    assert "Geen geheim ingesteld" in text
    assert "Niet gekoppeld" in text


async def test_integrations_page_shows_the_webhook_base_url(site: Site) -> None:
    set_settings(site, webhook_base_url="https://abc.trycloudflare.com")
    await site.login_as(SUPER)

    text = (await site.client.get("/admin/integrations")).text

    assert "https://abc.trycloudflare.com/webhooks/webex" in text
    assert "https://abc.trycloudflare.com/webhooks/wxcc" in text


async def test_integrations_page_says_when_nothing_was_checked_yet(site: Site) -> None:
    await site.login_as(SUPER)

    text = (await site.client.get("/admin/integrations")).text

    assert (
        "Nog niet gecontroleerd. Op de commandoregel doet python -m app.cli webhooks-list" in text
    )
    assert "doet python -m app.cli webhooks-health hetzelfde" in text


async def test_integrations_page_shows_the_last_checks_read_only(site: Site) -> None:
    app = site.app
    reports = ReportStore(app.state.engine)
    tunnel = "https://old.trycloudflare.com"
    listing = Listing(
        [
            Registration(
                "webex",
                "w1",
                "meetings/started",
                f"{tunnel}/webhooks/webex",
                "hostEmail=host-demo@example.nl",
                "active",
                True,
                State.STALE,
                Reason.OTHER_TARGET,
            ),
            Registration(
                "wxcc",
                "s1",
                "task events",
                "https://abc.example/webhooks/wxcc",
                "",
                "-",
                None,
                State.CURRENT,
                Reason.NONE,
            ),
        ],
        missing=["webex meetings/ended [host-demo@example.nl]"],
        errors=[ListingError("webex", "rejected_403")],
    )
    await reports.put(
        REGISTRATIONS_REPORT, listing_to_report(listing) | {"base": tunnel}, FRIDAY_0900
    )
    deliveries = [Delivery("webex", True, 530, Outcome.PROXY_ERROR)]
    await reports.put(
        HEALTH_REPORT, deliveries_to_report(deliveries) | {"base": tunnel}, FRIDAY_0900
    )
    await site.login_as(SUPER)

    text = (await site.client.get("/admin/integrations")).text

    assert "Verouderd" in text
    assert "Verwijst naar een ander adres" in text
    assert "Actueel" in text
    assert "<code>hostEmail=host-demo@example.nl</code>" in text
    assert "webex meetings/ended [host-demo@example.nl]" in text
    assert "De lijst van webex kon niet worden opgehaald (rejected_403)." in text
    assert "Fout in proxy of tunnel" in text
    assert "<td>530</td>" in text
    assert "<form" not in text.split("registrations-heading", 1)[1].split("groups-heading", 1)[0]


async def test_timeline_explains_a_work_item_that_could_not_be_ended(site: Site) -> None:
    booking_id = await _book(site, "demo")
    uow = site_uow(site)
    integration = IntegrationService(uow, site.clock, AdminService(uow, site.clock))
    await integration.record(booking_id, EventKind.END_NOT_POSSIBLE, detail="rejected_403")
    await integration.record(booking_id, EventKind.TASK_MARKED_CANCELLED)
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert "Taak kon niet worden beëindigd" in text
    assert "<code>rejected_403</code>" in text
    assert "Taak als geannuleerd gemarkeerd" in text
    assert "Beëindig de taak in Agent Desktop" in text


async def _failed_meeting(site: Site) -> int:
    """A booking of ``demo`` (with a Webex host) whose meeting job failed on an older version."""
    app = site.app
    uow = site_uow(site)
    async with uow.locked() as tx:
        demo = await tx.get_group("demo")
        assert demo is not None
        await tx.save_group(replace(demo, video_host_email="host@example.nl"))
    booking_id = await _book(site, "demo")
    queue = SqlJobQueue(app.state.engine)
    [meeting] = await queue.claim_due(site.clock.now(), {JobType.CREATE_VIDEO_ROOM}, set())
    await queue.fail(meeting.id, "rejected_400")
    old = IntegrationService(uow, site.clock, AdminService(uow, site.clock))  # no version
    await old.record(booking_id, EventKind.MEETING_FAILED, detail="rejected_400")
    with trace_scope():
        bind_level("demo", "demo")
        bind_booking(booking_id)
        await RequestEvents(uow, site.clock, "0.4.0-rc.7").record(
            RequestRecord("POST", "/v1/meetings", 400, "rejected_400", "ROUTER_42", 120)
        )
    return booking_id


async def test_the_booking_page_shows_jobs_requests_and_an_honest_hint(site: Site) -> None:
    # ADR 0068: the page of 2026-10-30 said "Webex's answer is above" with nothing above.
    booking_id = await _failed_meeting(site)
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert "bewaart het antwoord van Webex niet" in text
    assert "het antwoord van Webex staat hierboven" not in text
    assert "versie onbekend" in text
    assert "Achtergrondtaken" in text
    assert "Mislukt" in text
    assert 'name="job" value="create_video_room"' in text  # the retry button
    assert "<code>POST /v1/meetings</code>" in text
    assert "<code>ROUTER_42</code>" in text
    assert "0.4.0-rc.7" in text


async def test_without_bookings_manage_there_is_no_retry_button(site: Site) -> None:
    booking_id = await _failed_meeting(site)
    await site.login_as(AUDITOR)

    response = await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")

    assert 'name="job"' not in response.text


async def test_retry_plans_the_meeting_again_and_says_so(site: Site) -> None:
    booking_id = await _failed_meeting(site)
    await site.login_as(GROUP_ADMIN)
    url = f"/admin/groups/demo/bookings/{booking_id}/retry"

    response = await site.client.post(url, data={"job": "create_video_room"}, headers=SAME_ORIGIN)

    assert response.status_code == 303
    assert "done=retried" in response.headers["location"]
    page = (await site.client.get(response.headers["location"])).text
    assert "De taak is opnieuw gepland" in page
    assert 'name="job" value="create_video_room"' not in page  # pending now: no second button
    again = await site.client.post(url, data={"job": "send_confirmation"}, headers=SAME_ORIGIN)
    assert "done=retry_not_possible" in again.headers["location"]
    audit = (await site.client.get(f"/admin/audit?booking={booking_id}")).text
    assert "videomeeting opnieuw gepland" in audit  # the retry is filed under its booking


async def test_a_retry_counts_toward_the_planners_alert_with_its_platform_setting(
    settings: Settings, admin_db: str
) -> None:
    """ADR 0044: a retried call is a change; past ``planner_changes_alert_per_hour``, a warning."""
    limited = settings.model_copy(update={"planner_changes_alert_per_hour": 5})
    async with running_site(limited, admin_db) as site:
        booking_id = await _failed_meeting(site)
        await site.login_as(GROUP_ADMIN)
        url = f"/admin/groups/demo/bookings/{booking_id}/retry"
        for _ in range(7):
            response = await site.client.post(
                url, data={"job": "create_video_room"}, headers=SAME_ORIGIN
            )
            assert "done=retried" in response.headers["location"]
        alerts = [e for e in await audit_log(site) if e.action == CHANGES_ALERT.action]

    assert [(e.group, e.detail) for e in alerts] == [
        ("demo", f"actor:{GROUP_ADMIN.subject},changes:6")
    ]


async def _in_fallback(site: Site, slug: str) -> None:
    """Put the group in fallback to its own queue, as the worker does when the center is down."""
    async with site_uow(site).locked() as tx:
        group = await tx.get_group(slug)
        assert group is not None
        fallback = DispatchFallback.OWN_QUEUE
        kind = DispatchKind.CONTACT_CENTER
        await tx.save_group(replace(group, dispatch_kind=kind, dispatch_fallback=fallback))
        await tx.save_group_fallback(group.id, site.clock.now())


async def test_ending_a_fallback_by_hand_counts_toward_the_planners_alert(
    settings: Settings, admin_db: str
) -> None:
    """ADR 0044: ending a fallback by hand is a change, counted with the retries before it."""
    limited = settings.model_copy(update={"planner_changes_alert_per_hour": 5})
    async with running_site(limited, admin_db) as site:
        booking_id = await _failed_meeting(site)
        await site.login_as(GROUP_ADMIN)
        retry = f"/admin/groups/demo/bookings/{booking_id}/retry"
        for _ in range(5):
            await site.client.post(retry, data={"job": "create_video_room"}, headers=SAME_ORIGIN)
        await _in_fallback(site, "demo")
        ended = await site.client.post("/admin/groups/demo/queue/fallback/end", headers=SAME_ORIGIN)
        alerts = [e for e in await audit_log(site) if e.action == CHANGES_ALERT.action]

    assert "done=fallback_ended" in ended.headers["location"]
    assert [e.detail for e in alerts] == [f"actor:{GROUP_ADMIN.subject},changes:6"]


async def _with_meeting(site: Site, booking_id: int, meeting_id: str) -> None:
    """Give the booking the Webex meeting ``meeting_id``, as the worker would."""
    async with site_uow(site).locked() as tx:
        await tx.save_meeting(
            booking_id, MeetingRef(meeting_id, "https://site.webex.com/m/1"), connection=None
        )


async def test_the_meeting_id_is_on_the_agenda_and_the_booking_page(site: Site) -> None:
    """A planner can quote the meeting id to Webex support, also after the participant left."""
    booking_id = await _book(site, "demo")
    await _with_meeting(site, booking_id, "meeting-abc123")
    await site.login_as(GROUP_ADMIN)

    agenda = (await site.client.get("/admin/groups/demo/agenda?day=2026-01-02")).text
    detail = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text
    english = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}?lang=en")).text

    assert '<code class="muted">meeting-abc123</code>' in agenda
    assert "<dt>Meeting-ID</dt><dd><code>meeting-abc123</code></dd>" in detail
    assert "<dt>Meeting ID</dt>" in english
    assert "https://site.webex.com/m/1" not in agenda + detail  # the join link stays out


async def test_a_booking_without_a_meeting_shows_no_meeting_id(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)

    detail = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert "Meeting-ID" not in detail


def _from(page: str) -> dict[str, str]:
    """Return the headers of the button on ``page``: same origin, and the page as referrer."""
    return {**SAME_ORIGIN, "referer": f"http://testserver{page}"}


async def _contact_views(site: Site) -> list[tuple[str, int | None]]:
    """Return actor and booking of every *contact details shown* audit event, oldest first."""
    return [(e.actor, e.booking_id) for e in await audit_log(site) if e.detail == CONTACT_VIEWED]


async def test_the_contact_details_show_only_on_request_and_each_request_is_audited(
    site: Site,
) -> None:
    """ADR 0044 §2: name, address and number on Details, never by default (PO, 2026-11-08)."""
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)
    page = f"/admin/groups/demo/bookings/{booking_id}"

    plain = (await site.client.get(page)).text
    shown = (await site.client.get(f"{page}?contact=show", headers=_from(page))).text
    english = (await site.client.get(f"{page}?lang=en")).text

    # A link, not a form: the CSP blocks a form's redirect to an identity provider elsewhere.
    assert '<a class="button button--secondary" href="?contact=show#contact">' in plain
    assert ">Contactgegevens tonen</a>" in plain
    assert [v for v in ("Lovelace", "ada@example.org", "+31612345678") if v in plain] == []
    assert "<dt>Naam</dt><dd>Ada Lovelace</dd>" in shown
    assert '<a href="mailto:ada@example.org">ada@example.org</a>' in shown
    assert '<a href="tel:+31612345678">+31612345678</a>' in shown
    assert f'<a href="{page}#contact">Contactgegevens verbergen</a>' in shown
    assert ">Show contact details</a>" in english
    assert await _contact_views(site) == [(GROUP_ADMIN.subject, booking_id)]


async def test_the_contact_details_need_a_recent_login(site: Site) -> None:
    """ADR 0156 step 2: an older login goes past the identity provider first, as for a change."""
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)
    page = f"/admin/groups/demo/bookings/{booking_id}"
    await site.age_login(page)

    plain = await site.client.get(page)
    refused = await site.client.get(f"{page}?contact=show", headers=_from(page))

    assert plain.status_code == 200
    assert (refused.status_code, refused.headers["location"]) == (303, f"/admin/login?next={page}")
    assert "ada@example.org" not in refused.text
    assert await _contact_views(site) == []

    await site.login_as(GROUP_ADMIN)
    shown = await site.client.get(f"{page}?contact=show", headers=_from(page))

    assert "ada@example.org" in shown.text
    assert await _contact_views(site) == [(GROUP_ADMIN.subject, booking_id)]


async def _real_login(
    site: Site, age: timedelta | None, idp: FakeIdentityProvider | None = None
) -> httpx.Response:
    """Come back from the provider with a login made ``age`` ago; ``None``: it does not say."""
    (idp or site.idp).authenticated_at = None if age is None else site.clock.now() - age
    return await site.client.get("/admin/callback", params={"code": "c", "state": "state-1"})


async def test_above_the_limit_only_a_real_login_shows_the_contact_details_again(
    settings: Settings, admin_db: str
) -> None:
    """ADR 0158: the sessions end, single sign-on is refused, a real login goes on."""
    limited = settings.model_copy(update={"contact_reveals_login_limit": 2})
    async with running_site(limited, admin_db) as site:
        booking_id = await _book(site, "demo")
        await site.login_as(GROUP_ADMIN)
        page = f"/admin/groups/demo/bookings/{booking_id}"
        show = f"{page}?contact=show"
        for _ in range(2):
            assert "ada@example.org" in (await site.client.get(show, headers=_from(page))).text
        stolen = dict(site.client.cookies)
        site.clock.advance(timedelta(minutes=1))

        over = await site.client.get(show, headers=_from(page))

        assert (over.status_code, over.headers["location"]) == (
            303,
            "https://idp.test/authorize?x=1",
        )
        assert site.idp.fresh[-1] is True
        assert (await site.client.get(page)).status_code == 303  # the session has ended

        for age in (timedelta(hours=2), None):
            silent = await _real_login(site, age)
            assert silent.status_code == 401
            assert "echt opnieuw inloggen" in silent.text
            assert "ada@example.org" not in (await site.client.get(show, headers=_from(page))).text
            await site.login_as(GROUP_ADMIN)  # an ordinary login still opens the page
            again = await site.client.get(show, headers=_from(page))
            assert again.headers["location"] == "https://idp.test/authorize?x=1"

        site.clock.advance(timedelta(minutes=1))
        await site.client.get(show, headers=_from(page))
        asked = httpx.Cookies(site.client.cookies)
        site.clock.advance(timedelta(minutes=1))
        for answer in range(2):  # the same question answered twice starts one count, not two
            site.client.cookies = httpx.Cookies(asked)
            back = await _real_login(site, timedelta())
            assert (back.status_code, back.headers["location"]) == (303, page)
            text = (await site.client.get(show, headers=_from(page))).text
            assert "ada@example.org" in text, answer
        assert "ada@example.org" not in (await site.client.get(show, headers=_from(page))).text

        site.client.cookies.clear()
        site.client.cookies.update(stolen)
        assert (await site.client.get(page)).status_code == 303
        log = await audit_log(site)
        signals = [e for e in log if e.action == PROOF_EVENT]

    assert len(signals) == 2  # the first time, and when the real login was used up
    assert {(e.group, e.reason) for e in signals} == {("demo", "contact_limit_reached")}
    unproven = {e.actor for e in log if e.reason == "login_not_proven"}
    assert unproven == {GROUP_ADMIN.subject}


async def test_a_real_login_is_also_checked_at_an_organisation_s_own_provider(
    settings: Settings, admin_db: str
) -> None:
    """ADR 0158: the login goes to the provider of the session, which must report it."""
    limited = settings.model_copy(
        update={"contact_reveals_login_limit": 1, "organisation_idps_enabled": True}
    )
    async with running_site(limited, admin_db) as site:
        booking_id = await _book(site, "demo")
        await route_domain(site)
        idp = site.providers.adapters["org-a"] = FakeIdentityProvider()
        idp.next_claims = LoginClaims(
            "idp:org-a:1", "Jan", entitlements=frozenset({"openplanner:org_admin:demo"})
        )
        idp.email = "jan@acme-a.nl"
        await site.client.post("/admin/login", data={"identifier": idp.email}, headers=SAME_ORIGIN)
        assert (await _real_login(site, None, idp)).status_code == 303  # an ordinary login
        page = f"/admin/groups/demo/bookings/{booking_id}"
        show = f"{page}?contact=show"
        assert "ada@example.org" in (await site.client.get(show, headers=_from(page))).text

        for age in (timedelta(hours=2), None):
            await site.client.get(show, headers=_from(page))
            assert idp.fresh[-1] is True
            assert (await _real_login(site, age, idp)).status_code == 401
            await site.client.post(
                "/admin/login", data={"identifier": idp.email}, headers=SAME_ORIGIN
            )
            await _real_login(site, None, idp)
        site.clock.advance(timedelta(minutes=1))
        await site.client.get(show, headers=_from(page))
        assert (await _real_login(site, timedelta(), idp)).status_code == 303

        assert "ada@example.org" in (await site.client.get(show, headers=_from(page))).text


async def test_a_shared_address_never_starts_a_new_login(site: Site) -> None:
    """Only the button asks for the login; a planted link just opens the page."""
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)
    page = f"/admin/groups/demo/bookings/{booking_id}"
    await site.age_login(page)

    response = await site.client.get(f"{page}?contact=show", headers={"sec-fetch-site": "none"})

    assert response.status_code == 200
    assert "ada@example.org" not in response.text
    assert await _contact_views(site) == []
    # Without the anchor: to the address it is on, a link with one only scrolls.
    assert 'href="?contact=show">' in response.text


async def test_the_alert_on_many_requests_follows_the_platform_setting(
    settings: Settings, admin_db: str
) -> None:
    """ADR 0044 §2: past ``contact_reveals_alert_per_hour`` requests, one system event."""
    limited = settings.model_copy(update={"contact_reveals_alert_per_hour": 5})
    async with running_site(limited, admin_db) as site:
        booking_id = await _book(site, "demo")
        await site.login_as(GROUP_ADMIN)
        page = f"/admin/groups/demo/bookings/{booking_id}"
        for _ in range(7):
            shown = await site.client.get(f"{page}?contact=show", headers=_from(page))
            assert "ada@example.org" in shown.text
        alerts = [e for e in await audit_log(site) if e.action == REVEALS_ALERT.action]

    assert [(e.group, e.detail) for e in alerts] == [
        ("demo", f"actor:{GROUP_ADMIN.subject},reveals:6")
    ]


@pytest.mark.parametrize(
    ("headers", "referer"),
    [
        ({"sec-fetch-site": "cross-site"}, "PAGE"),
        ({"sec-fetch-site": "same-site"}, "PAGE"),
        ({"sec-fetch-site": "none"}, ""),
        ({}, ""),
        ({}, "https://elders.example/"),
        (SAME_ORIGIN, ""),
        (SAME_ORIGIN, "http://testserver/admin/groups/demo/agenda"),
        ({}, "http://testserver.example/admin/groups/demo/bookings/ID"),
        ({**SAME_ORIGIN, "sec-purpose": "prefetch;prerender"}, "PAGE"),
        ({**SAME_ORIGIN, "purpose": "prefetch"}, "PAGE"),
    ],
    ids=[
        "cross-site",
        "same-site",
        "typed-shared-or-bookmarked",
        "no-header",
        "foreign-referer",
        "no-referer",
        "other-page-of-the-portal",
        "look-alike-host",
        "prerender",
        "legacy-prefetch",
    ],
)
async def test_only_the_button_on_the_page_shows_the_contact_details(
    site: Site, headers: dict[str, str], referer: str
) -> None:
    """A shared, bookmarked, crafted or planted address shows and writes nothing."""
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)
    page = f"/admin/groups/demo/bookings/{booking_id}"
    if referer:
        referer = referer.replace("PAGE", f"http://testserver{page}").replace("ID", str(booking_id))
        headers = {**headers, "referer": referer}

    response = await site.client.get(f"{page}?contact=show", headers=headers)

    assert response.status_code == 200
    assert "ada@example.org" not in response.text
    assert ">Contactgegevens tonen</a>" in response.text
    assert await _contact_views(site) == []


async def test_behind_a_proxy_the_path_of_the_page_is_enough(site: Site) -> None:
    """With Fetch Metadata the browser vouches for the origin; a proxy may change the scheme."""
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)
    page = f"/admin/groups/demo/bookings/{booking_id}"
    button = {**SAME_ORIGIN, "referer": f"https://portal.voorbeeld.nl{page}"}

    text = (await site.client.get(f"{page}?contact=show", headers=button)).text

    assert '<a href="mailto:ada@example.org">ada@example.org</a>' in text
    assert await _contact_views(site) == [(GROUP_ADMIN.subject, booking_id)]


async def test_an_older_browser_shows_them_from_the_page_itself(site: Site) -> None:
    """Without Fetch Metadata the page's own address as referrer stands in for the button."""
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)
    page = f"/admin/groups/demo/bookings/{booking_id}"

    text = (
        await site.client.get(
            f"{page}?contact=show", headers={"referer": f"http://testserver{page}"}
        )
    ).text

    assert '<a href="mailto:ada@example.org">ada@example.org</a>' in text
    assert await _contact_views(site) == [(GROUP_ADMIN.subject, booking_id)]


async def test_the_mail_link_encodes_what_could_fill_other_fields_of_the_draft(
    site: Site,
) -> None:
    """RFC 6068: ``?``, ``=`` and ``&`` before the ``@`` must not become cc, subject or body."""
    booking_id = await _book(site, "demo", replace(ADA, email="ada?cc=x&body=y@example.org"))
    await site.login_as(GROUP_ADMIN)

    text = (
        await site.client.get(
            f"/admin/groups/demo/bookings/{booking_id}?contact=show",
            headers=_from(f"/admin/groups/demo/bookings/{booking_id}"),
        )
    ).text

    assert 'href="mailto:ada%3Fcc%3Dx%26body%3Dy@example.org"' in text
    assert ">ada?cc=x&amp;body=y@example.org</a>" in text


async def test_after_the_purge_the_page_says_the_contact_details_are_deleted(site: Site) -> None:
    booking_id = await _book(site, "demo")
    async with site_uow(site).locked() as tx:
        await tx.purge_personal_data(booking_id, site.clock.now())
    await site.login_as(GROUP_ADMIN)

    text = (
        await site.client.get(
            f"/admin/groups/demo/bookings/{booking_id}?contact=show",
            headers=_from(f"/admin/groups/demo/bookings/{booking_id}"),
        )
    ).text

    assert "De persoonsgegevens van deze afspraak zijn verwijderd." in text
    assert "Contactgegevens tonen" not in text
    assert await _contact_views(site) == []


@pytest.mark.parametrize("principal", [AUDITOR, OUTSIDER], ids=["auditor", "outsider"])
async def test_without_bookings_view_the_contact_details_are_refused(
    site: Site, principal: Principal
) -> None:
    booking_id = await _book(site, "demo")
    await site.login_as(principal)

    response = await site.client.get(
        f"/admin/groups/demo/bookings/{booking_id}?contact=show",
        headers=_from(f"/admin/groups/demo/bookings/{booking_id}"),
    )

    assert response.status_code == 403
    assert "ada@example.org" not in response.text
    assert await _contact_views(site) == []


async def test_a_booking_without_a_host_says_why_it_has_no_meeting(site: Site) -> None:
    # ADR 0139 point 1: the worker skipped it without a trace and the page said nothing.
    booking_id = await _book(site, "demo")
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert 'id="meeting-gap"' in text
    assert 'data-gap-tone="warning"' in text
    assert "heeft geen Webex-host" in text


async def test_without_a_connection_the_page_names_the_missing_connection(site: Site) -> None:
    booking_id = await _failed_meeting(site)  # a host, but this site has no Webex connection
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert "geen Webex-verbinding om hem mee aan te maken" in text
    assert "heeft geen Webex-host" not in text


async def test_a_failed_meeting_job_is_named_above_the_jobs(video_site: Site) -> None:
    booking_id = await _failed_meeting(video_site)  # a connection is there: the job failed
    await video_site.login_as(GROUP_ADMIN)

    text = (await video_site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert "taak die de meeting aanmaakt is mislukt" in text
    assert "geen Webex-verbinding om hem mee aan te maken" not in text


async def test_a_booking_with_a_meeting_shows_no_gap(site: Site) -> None:
    booking_id = await _book(site, "demo")
    await _with_meeting(site, booking_id, "m-1")
    await site.login_as(GROUP_ADMIN)

    text = (await site.client.get(f"/admin/groups/demo/bookings/{booking_id}")).text

    assert 'id="meeting-gap"' not in text
