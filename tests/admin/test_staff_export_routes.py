"""The staff list as CSV for an access review (ADR 0046 point 6, step 2d)."""

import csv
import io
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from app.adapters.db.staff import StaffQueries
from app.admin.staff_export import header, rows
from app.domain.authorization import Role, Scope
from app.domain.csv_export import to_csv
from app.domain.staff import EXPORTED_EVENT, StaffFilter, StaffMember
from app.i18n import BoundGettext, Translator, load_catalogues
from tests.support.admin_site import (
    AUDITOR,
    GROUP_ADMIN,
    ORG_ADMIN,
    OUTSIDER,
    SUPER,
    Site,
    audit_rows,
)

URL = "/admin/staff/export.csv"


def _table(content: bytes) -> list[dict[str, str]]:
    text = content.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(text), delimiter=";"))


async def test_the_export_is_the_list_inside_the_viewers_scope_one_row_per_grant(
    site: Site,
) -> None:
    for principal in (GROUP_ADMIN, ORG_ADMIN, OUTSIDER, SUPER):
        await site.login_as(principal)

    response = await site.client.get(URL)

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"].startswith('attachment; filename="staff-')
    assert response.headers["cache-control"] == "no-store"
    assert len(response.headers["x-content-sha256"]) == 64
    assert response.content.startswith("﻿".encode())
    rows = _table(response.content)
    assert {r["Naam"] for r in rows} == {"Gina Group", "Olaf Org", "Otto Other", "Sanne Super"}
    gina = [r for r in rows if r["Naam"] == "Gina Group"]
    assert [r["Rol"] for r in gina] == ["Dienstbeheerder"]
    assert gina[0]["Groep"]
    assert gina[0]["Organisatie"]
    assert gina[0]["Status"] == "Actief"
    assert gina[0]["Lang niet ingelogd"] == "Nee"


async def test_each_viewer_exports_only_what_they_may_see(site: Site) -> None:
    for principal in (SUPER, GROUP_ADMIN, ORG_ADMIN, OUTSIDER):
        await site.login_as(principal)
    await site.login_as(GROUP_ADMIN)

    seen_by_group = {r["Naam"] for r in _table((await site.client.get(URL)).content)}
    await site.login_as(OUTSIDER)
    seen_by_outsider = {r["Naam"] for r in _table((await site.client.get(URL)).content)}

    assert seen_by_group == {"Gina Group"}
    assert seen_by_outsider == {"Otto Other"}  # nobody sees a superuser but a superuser


async def test_the_export_follows_the_filter_of_the_list(site: Site) -> None:
    await site.login_as(GROUP_ADMIN)
    site.clock.advance(timedelta(days=91))
    await site.login_as(ORG_ADMIN)
    page = (await site.client.get("/admin/staff", params={"dormant": "1"})).text
    assert 'href="/admin/staff/export.csv?dormant=1"' in page

    rows = _table((await site.client.get(URL, params={"dormant": "1"})).content)

    assert {r["Naam"] for r in rows} == {"Gina Group"}
    assert rows[0]["Lang niet ingelogd"] == "Ja"


async def test_every_export_is_an_audit_event_at_the_organisation(site: Site) -> None:
    await site.login_as(ORG_ADMIN)
    await site.client.get(URL)

    exported = [r for r in await audit_rows(site) if r[1] == EXPORTED_EVENT]

    assert exported == [("sub-org", EXPORTED_EVENT, "success", "", "demo", "rows:1")]
    await site.login_as(AUDITOR)
    text = (await site.client.get("/admin/audit", params={"category": "audit"})).text
    assert "Medewerkerslijst geëxporteerd" in text


async def test_a_request_from_another_site_is_refused_and_writes_no_event(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    response = await site.client.get(URL, headers={"sec-fetch-site": "cross-site"})

    assert response.status_code == 403
    assert [r for r in await audit_rows(site) if r[1] == EXPORTED_EVENT] == []


async def test_a_person_who_is_not_signed_in_gets_no_file(site: Site) -> None:
    response = await site.client.get(URL)

    assert response.status_code != 200
    assert b"Naam" not in response.content


def test_a_name_that_looks_like_a_formula_is_written_as_text() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    member = StaffMember(
        "s-1", '=HYPERLINK("x")', frozenset({Role.AGENT}), frozenset(), now, now, now
    )
    texts = BoundGettext(Translator(load_catalogues()), "en")

    body = rows([member], ({}, {}), now, ZoneInfo("Europe/Amsterdam"), texts)
    document = to_csv(header(texts), body)

    assert body[0][0] == '=HYPERLINK("x")'  # the row holds the name; the writer escapes it
    assert "'=HYPERLINK" in document
    assert ";=HYPERLINK" not in document


def test_an_erased_person_has_neither_name_nor_address_and_a_person_without_place_one_row() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)
    erased = StaffMember("s-2", "", frozenset(), frozenset(), now, now, now).erased(now)
    boss = StaffMember("s-3", "Sanne", frozenset({Role.SUPERUSER}), frozenset(), now, now, now)
    texts = BoundGettext(Translator(load_catalogues()), "en")

    body = rows([erased, boss], ({}, {}), now, ZoneInfo("UTC"), texts)

    assert [(r[0], r[1], r[2], r[4]) for r in body] == [
        ("Erased staff member", "", "Erased", ""),
        ("Sanne", "", "Active", "Superuser"),
    ]


async def test_an_export_with_more_rows_than_the_limit_is_refused_and_audited(site: Site) -> None:
    # The limit counts the rows of the file (one per grant), not the people.
    for principal in (GROUP_ADMIN, ORG_ADMIN, SUPER):
        await site.login_as(principal)
    live = site.app.state.live_settings  # the request follows the live settings
    live.settings = live.settings.model_copy(update={"audit_export_max_rows": 1})

    response = await site.client.get(URL, follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/staff")
    assert "refused=too_many_rows" in response.headers["location"]
    failures = [row for row in await audit_rows(site) if row[1] == EXPORTED_EVENT]
    assert [(row[2], row[3]) for row in failures] == [("failure", "too_many_rows")]


def _count_directory_loads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count every full load of the staff directory (``list_staff``) from now on."""
    loads: list[int] = []
    original = StaffQueries.list_staff

    async def counting(self: Any, scope: Scope, narrow: StaffFilter) -> list[StaffMember]:
        loads.append(1)
        return await original(self, scope, narrow)

    monkeypatch.setattr(StaffQueries, "list_staff", counting)
    return loads


async def test_an_export_loads_the_directory_once(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The list needs every provider for its filter; the file does not, so no second load.
    await site.login_as(SUPER)
    loads = _count_directory_loads(monkeypatch)

    response = await site.client.get(URL)

    assert response.status_code == 200
    assert len(loads) == 1


async def test_an_export_that_names_a_provider_still_checks_it_against_the_known_ones(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    await site.login_as(SUPER)
    loads = _count_directory_loads(monkeypatch)

    response = await site.client.get(URL, params={"provider": "platform"})

    assert response.status_code == 200
    assert len(loads) == 2  # the providers, then the people of that provider


async def test_a_refused_export_loads_no_directory_when_the_people_alone_exceed_the_limit(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every person is at least one row, so more people than rows is refused before loading.
    for principal in (GROUP_ADMIN, ORG_ADMIN, SUPER):
        await site.login_as(principal)
    live = site.app.state.live_settings
    live.settings = live.settings.model_copy(update={"audit_export_max_rows": 1})
    loads = _count_directory_loads(monkeypatch)

    response = await site.client.get(URL, follow_redirects=False)

    assert "refused=too_many_rows" in response.headers["location"]
    assert loads == []
