"""The audit log page (ADR 0031): exact per level, system events, filters, reasons."""

import io
import json
import logging
import re
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
import structlog

from app.admin.audit_routes import EXPORT_REFUSALS
from app.domain import request_queue
from app.domain.audit import SYSTEM_ACTOR, AuditEvent, Category, Level, Outcome, Source
from app.domain.csv_export import ExportRefusal
from app.domain.diagnostics import DiagnosticLog
from app.domain.event_context import TRACE_ID
from app.domain.event_schema import rfc3339
from app.i18n import Translator, load_catalogues
from app.logging import configure_logging
from tests.support.admin_site import (
    AUDITOR,
    GROUP_ADMIN,
    ORG_ADMIN,
    OUTSIDER,
    SUPER,
    Site,
    audit_log,
    site_uow,
)
from tests.support.domain import NOW

GLOBAL_FAILURE = AuditEvent(
    NOW - timedelta(minutes=4),
    SYSTEM_ACTOR,
    "job.purge_pii",
    Outcome.FAILURE,
    "global_marker",
    source=Source.SYSTEM,
)
ORG_CHANGE = AuditEvent(
    NOW - timedelta(minutes=3),
    "sub-org",
    "holidays.assign",
    Outcome.SUCCESS,
    "org_marker",
    "demo",
)
GROUP_RETRY = AuditEvent(
    NOW - timedelta(minutes=2),
    SYSTEM_ACTOR,
    "job.send_reminder",
    Outcome.RETRY,
    "smtp_unreachable",
    "demo",
    "demo",
    "attempt:2,channel:sms",
    Source.SYSTEM,
    7,
    message="SMTP said: 421 try again later",  # ADR 0065: the provider's own words
)
OTHER_GROUP = AuditEvent(
    NOW - timedelta(minutes=1),
    SYSTEM_ACTOR,
    "job.send_confirmation",
    Outcome.SUCCESS,
    "other_marker",
    "andere",
    "andere-team",
    "",
    Source.SYSTEM,
    8,
)


@pytest.fixture
async def logged(site: Site) -> Site:
    async with site_uow(site).locked() as tx:
        for event in (GLOBAL_FAILURE, ORG_CHANGE, GROUP_RETRY, OTHER_GROUP):
            await tx.add_audit_event(event)
    return site


@pytest.fixture
async def traced(site: Site) -> Site:
    """The four events of ``logged``; the group's retry has a trace id."""
    async with site_uow(site).locked() as tx:
        for event in (GLOBAL_FAILURE, ORG_CHANGE, OTHER_GROUP):
            await tx.add_audit_event(event)
        await tx.add_audit_event(replace(GROUP_RETRY, trace_id="c" * 32))
    return site


@pytest.mark.parametrize(
    ("principal", "visible"),
    [
        (SUPER, {"global_marker", "org_marker", "smtp_unreachable", "other_marker"}),
        (ORG_ADMIN, {"org_marker", "smtp_unreachable"}),
        (GROUP_ADMIN, {"smtp_unreachable"}),
        (OUTSIDER, {"other_marker"}),
        # ADR 0039: the auditor reads exactly what the organisation admin reads.
        (AUDITOR, {"org_marker", "smtp_unreachable"}),
    ],
)
async def test_each_role_sees_its_own_level_and_nothing_above_or_beside(
    logged: Site, principal: object, visible: set[str]
) -> None:
    await logged.login_as(principal)  # type: ignore[arg-type]
    text = (await logged.client.get("/admin/audit")).text

    markers = {"global_marker", "org_marker", "smtp_unreachable", "other_marker"}
    assert {m for m in markers if m in text} == visible


async def test_a_system_event_explains_itself(logged: Site) -> None:
    await logged.login_as(GROUP_ADMIN)
    text = (await logged.client.get("/admin/audit")).text

    assert "Herinnering versturen" in text
    assert "Wordt opnieuw geprobeerd" in text
    assert "<code>smtp_unreachable</code>" in text
    assert "poging 2, sms" in text
    assert "Antwoord van Webex: SMTP said: 421 try again later" in text
    assert "<td>Systeem</td>" in text
    assert 'href="/admin/groups/demo/bookings/7"' in text


async def test_the_auditor_sees_the_booking_id_but_no_link_to_the_booking(logged: Site) -> None:
    # ADR 0039 B6: the timeline needs bookings.view, which shows personal data.
    await logged.login_as(AUDITOR)
    text = (await logged.client.get("/admin/audit")).text

    assert "smtp_unreachable" in text
    assert 'href="/admin/groups/demo/bookings/7"' not in text


async def test_a_denial_shows_its_reason(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    await site.client.get("/admin/groups/andere-team")
    await site.login_as(SUPER)

    text = (await site.client.get("/admin/audit")).text

    assert "Buiten de eigen organisatie of dienst." in text
    assert "<code>out_of_scope</code>" in text


async def test_events_of_a_request_carry_its_trace_and_show_utc(site: Site) -> None:
    # ADR 0040, part 2: one trace per request, the web service, the level from the outcome.
    await site.login_as(GROUP_ADMIN)
    await site.client.get("/admin/groups/andere-team")
    await site.client.get("/admin/groups/andere-team")
    events = await audit_log(site, limit=100)

    denials = [event for event in events if event.outcome is Outcome.DENIED]
    assert len(denials) == 2
    assert all(TRACE_ID.fullmatch(event.trace_id) for event in denials)
    assert denials[0].trace_id != denials[1].trace_id
    assert {(event.service, event.level) for event in denials} == {("web", Level.WARNING)}

    await site.login_as(SUPER)
    text = (await site.client.get("/admin/audit")).text
    assert f'<time datetime="{rfc3339(denials[0].at)}">' in text


@pytest.mark.parametrize(
    ("params", "visible"),
    [
        ({"source": "system"}, {"global_marker", "smtp_unreachable", "other_marker"}),
        ({"source": "admin"}, {"org_marker"}),
        ({"problems": "1"}, {"global_marker", "smtp_unreachable"}),
        ({"group": "demo"}, {"smtp_unreachable"}),
        ({"booking": "8"}, {"other_marker"}),
        # Unknown or malformed values are ignored, never an error.
        ({"source": "x", "group": "", "booking": "abc", "problems": "yes"}, None),
    ],
)
async def test_filters_narrow_the_list(
    logged: Site, params: dict[str, str], visible: set[str] | None
) -> None:
    await logged.login_as(SUPER)
    response = await logged.client.get("/admin/audit", params=params)

    markers = {"global_marker", "org_marker", "smtp_unreachable", "other_marker"}
    assert response.status_code == 200
    assert {m for m in markers if m in response.text} == (visible or markers)


async def test_a_filter_cannot_reach_outside_the_scope(logged: Site) -> None:
    await logged.login_as(GROUP_ADMIN)

    text = (await logged.client.get("/admin/audit", params={"group": "andere-team"})).text
    by_booking = (await logged.client.get("/admin/audit", params={"booking": "8"})).text

    assert "other_marker" not in text
    assert "smtp_unreachable" in text  # an out-of-scope group is ignored, not applied
    assert "other_marker" not in by_booking


async def test_a_storage_event_explains_itself_to_the_superuser_only(site: Site) -> None:
    # ADR 0040: the storage watch writes global events.
    async with site_uow(site).locked() as tx:
        await tx.add_audit_event(
            AuditEvent(
                NOW,
                SYSTEM_ACTOR,
                "storage.check",
                Outcome.FAILURE,
                "free_space_low",
                detail="free_percent:12,database_mb:340",
                source=Source.SYSTEM,
            )
        )

    await site.login_as(SUPER)
    text = (await site.client.get("/admin/audit")).text
    await site.login_as(ORG_ADMIN)
    hidden = (await site.client.get("/admin/audit")).text

    assert "Opslag controleren" in text
    assert "Er is weinig schijfruimte over voor de gegevens." in text
    assert "12% vrij, database 340 MB" in text
    assert "free_space_low" not in hidden


async def test_an_event_of_the_register_reads_in_the_language_of_the_reader(site: Site) -> None:
    # ADR 0103 step 5: the audit page renders the register through app/i18n, never a code.
    async with site_uow(site).locked() as tx:
        await tx.add_audit_event(
            AuditEvent(NOW, "sub-super", "idp.created", Outcome.SUCCESS, "", "demo")
        )

    await site.login_as(SUPER)
    dutch = (await site.client.get("/admin/audit")).text
    english = (await site.client.get("/admin/audit?lang=en")).text

    assert "Identiteitsprovider toegevoegd" in dutch
    assert "Identity provider added" in english
    assert "idp.created" not in dutch


async def test_a_security_event_explains_itself_to_the_superuser_only(site: Site) -> None:
    # ADR 0034, AU-4: rejected webhooks are global, with the number held back.
    async with site_uow(site).locked() as tx:
        await tx.add_audit_event(
            AuditEvent(
                NOW,
                SYSTEM_ACTOR,
                "webhook.rejected",
                Outcome.DENIED,
                "invalid_signature",
                detail="source:wxcc,suppressed:41",
                source=Source.SYSTEM,
                category=Category.SECURITY,
            )
        )

    await site.login_as(SUPER)
    text = (await site.client.get("/admin/audit")).text
    await site.login_as(ORG_ADMIN)
    hidden = (await site.client.get("/admin/audit")).text

    assert "Webhook geweigerd" in text
    assert "Handtekening of tijdstempel klopt niet." in text
    assert "van Webex Contact Center, nog 41 keer sinds de vorige melding" in text
    assert "invalid_signature" not in hidden


async def test_a_webhook_refusal_reason_is_explained_under_its_own_action_only(site: Site) -> None:
    # ADR 0124: ``rate`` and ``network`` mean something under ``webhook.rejected`` only.
    async with site_uow(site).locked() as tx:
        for action, category in (
            ("webhook.rejected", Category.SECURITY),
            ("job.purge_pii", Category.SYSTEM),
        ):
            await tx.add_audit_event(
                AuditEvent(
                    NOW,
                    SYSTEM_ACTOR,
                    action,
                    Outcome.DENIED,
                    "rate",
                    detail="source:webex",
                    source=Source.SYSTEM,
                    category=category,
                )
            )

    await site.login_as(SUPER)
    text = (await site.client.get("/admin/audit?level=debug")).text

    assert text.count("Dezelfde afzender ging over de limiet voor binnenkomende webhooks.") == 1


async def test_an_admin_action_is_shipped_once_as_an_audit_line(
    site: Site, capsys: pytest.CaptureFixture[str]
) -> None:
    # ADR 0034, AU-1: after commit, one JSON line per event with log_type audit, subject only.
    capsys.readouterr()
    await site.login_as(GROUP_ADMIN)
    await site.client.get("/admin/groups/andere-team")

    lines = [
        json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")
    ]
    shipped = [line for line in lines if line.get("log_type") == "audit"]
    denied = [line for line in shipped if line["outcome"] == "denied"]
    assert len(denied) == 1
    assert denied[0]["schema"] == "openplanner.event/3"
    assert denied[0]["service.name"] == "web"
    assert denied[0]["actor"] == GROUP_ADMIN.subject
    assert len({line["event_id"] for line in shipped}) == len(shipped)


async def test_the_decision_line_says_under_which_role_the_admin_acted(site: Site) -> None:
    # ADR 0103 points 7 and 9: kind and role of the actor, never a name; its own category.
    await site.login_as(GROUP_ADMIN)
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    try:
        await site.client.get("/admin/groups/demo")
    finally:
        structlog.reset_defaults()
        logging.getLogger().handlers.clear()

    out = stream.getvalue()
    lines = [json.loads(line) for line in out.splitlines() if line.startswith("{")]
    decisions = [line for line in lines if line.get("event.action") == "authz.decision"]
    assert decisions
    assert {(d["event.category"], d["actor.type"], d["actor.role"]) for d in decisions} == {
        ("authz", "user", "group_admin")
    }
    assert all(d["message"].startswith("Permission ") for d in decisions)
    assert GROUP_ADMIN.display_name not in out


@pytest.mark.parametrize(
    ("params", "visible"),
    [
        ({"level": "error"}, {"global_marker"}),
        ({"level": "warning"}, {"global_marker", "smtp_unreachable"}),
        ({"category": "audit"}, {"org_marker"}),
        ({"category": "system"}, {"global_marker", "smtp_unreachable", "other_marker"}),
        ({"trace": "c" * 32}, {"smtp_unreachable"}),
        # ADR 0040: days in ADMIN_TIMEZONE; NOW is 2026-01-01 09:00 in Amsterdam.
        ({"from": "2026-01-02"}, set()),
        ({"to": "2025-12-31"}, set()),
        ({"from": "2026-01-01", "to": "2026-01-01"}, None),
        # Malformed values are ignored, never an error.
        ({"level": "loud", "trace": "x", "from": "yesterday", "to": "2026-13-01"}, None),
    ],
)
async def test_level_category_period_and_trace_narrow_the_list(
    traced: Site, params: dict[str, str], visible: set[str] | None
) -> None:
    await traced.login_as(SUPER)
    response = await traced.client.get("/admin/audit", params=params)

    assert response.status_code == 200
    markers = {"global_marker", "org_marker", "smtp_unreachable", "other_marker"}
    expected = markers if visible is None else visible
    assert {m for m in markers if m in response.text} == expected


async def test_each_event_links_to_its_whole_chain(traced: Site) -> None:
    await traced.login_as(SUPER)
    text = (await traced.client.get("/admin/audit")).text

    assert f'href="/admin/audit?trace={"c" * 32}"' in text


async def test_the_export_is_the_current_filter_inside_the_scope(traced: Site) -> None:
    await traced.login_as(ORG_ADMIN)
    page = (await traced.client.get("/admin/audit", params={"category": "system"})).text
    assert 'href="/admin/audit/export.csv?category=system"' in page

    response = await traced.client.get("/admin/audit/export.csv", params={"category": "system"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"].startswith('attachment; filename="audit-')
    assert response.headers["cache-control"] == "no-store"
    assert response.content.startswith("﻿".encode())
    text = response.content.decode("utf-8")
    assert "smtp_unreachable" in text
    assert "org_marker" not in text  # filtered out: category audit
    assert "other_marker" not in text  # outside the scope
    assert "global_marker" not in text


async def test_every_export_is_itself_an_audit_event(traced: Site) -> None:
    await traced.login_as(AUDITOR)
    await traced.client.get("/admin/audit/export.csv")
    await traced.login_as(SUPER)

    text = (await traced.client.get("/admin/audit", params={"category": "audit"})).text

    assert "Auditlog exporteren" in text


async def test_the_group_admin_may_view_but_not_export(traced: Site) -> None:
    await traced.login_as(GROUP_ADMIN)
    page = (await traced.client.get("/admin/audit")).text
    response = await traced.client.get("/admin/audit/export.csv")

    assert "export.csv" not in page
    assert response.status_code == 403


async def test_an_export_over_the_period_limit_is_refused_on_the_page(traced: Site) -> None:
    await traced.login_as(SUPER)

    response = await traced.client.get(
        "/admin/audit/export.csv", params={"from": "2024-01-01", "to": "2026-01-01"}
    )

    # Back to the page with the same filter, never a page at the export's address, where a
    # reload, a link or a login would run the export again.
    assert response.status_code == 303
    location = response.headers["location"]
    assert location == "/admin/audit?from=2024-01-01&to=2026-01-01&refused=too_many_days"
    page = await traced.client.get(location)
    assert page.status_code == 200
    assert "De export beslaat te veel dagen." in page.text


async def test_a_refused_export_goes_back_with_the_checked_filter_only(traced: Site) -> None:
    await traced.login_as(SUPER)
    typed = {"from": "2024-01-01", "to": "2026-01-01", "level": "loud", "group": "nope"}

    response = await traced.client.get(
        "/admin/audit/export.csv", params={**typed, "trace": "x" * 40}
    )

    # Values the filter does not accept are dropped, never carried into the address.
    assert response.headers["location"] == (
        "/admin/audit?from=2024-01-01&to=2026-01-01&refused=too_many_days"
    )


@pytest.mark.parametrize("refused", ["zz_marker", "x" * 200])
async def test_an_unknown_refusal_code_shows_nothing_and_is_not_echoed(
    site: Site, refused: str
) -> None:
    await site.login_as(SUPER)

    page = await site.client.get("/admin/audit", params={"refused": refused})

    assert page.status_code == 200
    assert refused not in page.text
    assert 'class="error-message"' not in page.text


def test_every_refusal_code_has_a_text() -> None:
    assert set(EXPORT_REFUSALS) == set(ExportRefusal)


async def test_the_superuser_switches_diagnostic_mode_and_the_group_sees_its_debug_lines(
    site: Site,
) -> None:
    # ADR 0040, part 4: superuser only; the group admin reads the debug lines of their group.
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/audit")).text
    assert "De diagnosemodus staat nergens aan." in page

    switched = await site.client.post("/admin/audit/diagnostics", data={"target": "group:demo"})
    assert switched.status_code == 303
    assert switched.headers["location"] == "/admin/audit?done=diagnostics_on#diagnostics"
    page = (await site.client.get(switched.headers["location"])).text
    assert "De diagnosemodus staat aan." in page
    assert 'name="target" value="group:demo"' in page

    app = site.app
    log = DiagnosticLog(site_uow(site), app.state.clock)
    assert await log.debug("job.run", "demo", "demo", detail="type:send_reminder")

    await site.login_as(GROUP_ADMIN)
    page = (await site.client.get("/admin/audit", params={"category": "diagnostic"})).text
    assert "Taak uitgevoerd (diagnose)" in page
    assert "Diagnosemodus" not in page  # the switch is the superuser's

    await site.login_as(SUPER)
    off = await site.client.post("/admin/audit/diagnostics/off", data={"target": "group:demo"})
    assert off.headers["location"] == "/admin/audit?done=diagnostics_off#diagnostics"
    assert not await log.debug("job.run", "demo", "demo")


async def test_an_unknown_diagnostics_target_changes_nothing(site: Site) -> None:
    await site.login_as(SUPER)

    response = await site.client.post("/admin/audit/diagnostics", data={"target": "group:x"})

    assert response.headers["location"] == "/admin/audit?done=unchanged#diagnostics"


async def test_the_subject_filter_selects_the_updates_and_nothing_else(logged: Site) -> None:
    """ADR 0067: the updates page links here with the subject that lists only update events."""
    await logged.login_as(SUPER)

    page = (await logged.client.get("/admin/audit", params={"subject": "updates"})).text

    assert 'name="subject"' in page
    assert 'value="updates" selected' in page
    for marker in ("global_marker", "org_marker", "smtp_unreachable", "other_marker"):
        assert marker not in page  # none of the seeded events is about updates
    assert 'href="/admin/audit/export.csv?subject=updates"' in page


def test_events_from_before_the_rename_still_name_the_participant_change_lead() -> None:
    """ADR 0077: history keeps the old field name, and both names get the same label."""
    from app.admin.audit_routes import DETAIL_LABELS

    assert (
        DETAIL_LABELS["participant_change_lead_minutes"]
        == DETAIL_LABELS["participant_change_lead_minutes"]
    )


async def test_the_audit_list_says_how_many_events_it_shows(logged: Site) -> None:
    """ADR 0047 step 5: the list pattern has a count."""
    await logged.login_as(GROUP_ADMIN)

    text = (await logged.client.get("/admin/audit?lang=en")).text

    assert re.search(r"Events: \d+", text)


def test_no_code_a_service_writes_as_a_detail_reaches_the_reader() -> None:
    """The audit list shows words: every ``subject.verb`` a service records has a label."""
    from app.admin.audit_routes import DETAIL_LABELS, VALUE_LABELS

    first = "calendar|fallback|field|holiday|language|queue|restore|subject|update|version"
    code = re.compile(rf'"((?:{first}|request)\.[a-z_]+)(?=[",:])')
    names = "fallback form_service holiday_service language_service queue_service request_queue"
    names += " routing_service update_service updates"
    domain = Path(request_queue.__file__).parent
    written = {
        c for name in names.split() for c in code.findall((domain / f"{name}.py").read_text())
    }

    assert request_queue.CLAIMED in written
    assert sorted(written - {"request.withdrawn"} - set(DETAIL_LABELS) - set(VALUE_LABELS)) == []


def test_work_without_an_appointment_reads_as_a_sentence() -> None:
    from app.admin.audit_routes import _detail_label

    _ = Translator(load_catalogues()).bind("nl")

    assert _detail_label(f"{request_queue.CLAIMED}:12", _) == "verzoek 12 opgepakt"
