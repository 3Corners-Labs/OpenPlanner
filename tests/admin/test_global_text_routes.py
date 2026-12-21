"""The platform's own texts (ADR 0004 §7): who may open the screen, what is stored and shown."""

import re
from datetime import timedelta

import pytest

from app.admin.global_text_routes import MAX_KEY_SHOWN, PAGE_SIZE
from app.i18n import load_catalogues
from app.i18n.po import parse_po
from tests.support.admin_site import (
    AUDITOR,
    GROUP_ADMIN,
    ORG_ADMIN,
    SAME_ORIGIN,
    SUPER,
    Site,
    audit_events,
    audit_rows,
)

TEXTS = "/admin/settings/texts"
INTRO = "Kies een moment; een gesprek duurt {minutes} minuten."
PO_HEADER = (
    'msgid ""\nmsgstr ""\n"Language: en\\n"\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
)


def _po(*entries: tuple[str, str]) -> bytes:
    return (PO_HEADER + "".join(f'msgid "{k}"\nmsgstr "{v}"\n\n' for k, v in entries)).encode()


async def test_the_languages_page_lists_every_language_with_its_completeness(site: Site) -> None:
    await site.login_as(SUPER)

    page = (await site.client.get(TEXTS)).text

    assert 'href="/admin/settings/texts/nl"' in page
    assert 'href="/admin/settings/texts/en"' in page
    assert "Nederlands" in page
    assert "English" in page
    assert "%" in page


async def test_the_texts_tab_sits_in_the_advanced_settings_row(site: Site) -> None:
    await site.login_as(SUPER)

    page = (await site.client.get("/admin/settings/values")).text

    assert f'href="{TEXTS}"' in page


async def test_a_section_lists_its_texts_with_the_shipped_text_and_the_dutch_source(
    site: Site,
) -> None:
    await site.login_as(SUPER)

    english = (await site.client.get(f"{TEXTS}/en?section=group")).text

    assert 'name="group.intro"' in english
    assert "Choose a day and time" in english  # as shipped in English
    assert "Nederlands: Kies een dag en tijd voor een videogesprek." in english
    assert "{minutes}" in english  # the placeholders it may use
    assert 'name="_section" value="group"' in english
    dutch = (await site.client.get(f"{TEXTS}/nl?section=group")).text
    assert "Nederlands: " not in dutch  # no second copy of the source beside the Dutch text


async def test_a_search_finds_a_text_by_its_key_or_by_a_word_of_it(site: Site) -> None:
    await site.login_as(SUPER)

    by_key = (await site.client.get(f"{TEXTS}/nl?find=booked.lapse")).text
    by_word = (await site.client.get(f"{TEXTS}/en?find=Choose+a+day")).text

    assert 'name="booked.lapse"' in by_key
    assert 'name="group.intro"' in by_word


async def test_a_long_section_is_paged_and_the_pages_link_to_each_other(site: Site) -> None:
    await site.login_as(SUPER)

    first = (await site.client.get(f"{TEXTS}/nl?section=reports")).text
    second = (await site.client.get(f"{TEXTS}/nl?section=reports&page=2")).text

    assert 'rel="next"' in first
    assert 'rel="prev"' not in first
    assert 'rel="prev"' in second
    assert len(re.findall(r'name="reports\.', first)) == PAGE_SIZE


async def test_a_saved_text_shows_for_every_organisation_at_once(site: Site) -> None:
    await site.login_as(SUPER)
    assert "Kies een dag en tijd" in (await site.client.get("/g/demo")).text

    saved = await site.client.post(
        f"{TEXTS}/nl",
        data={"group.intro": INTRO, "_section": "group", "_page": "1", "_find": ""},
        headers=SAME_ORIGIN,
    )

    assert saved.headers["location"] == f"{TEXTS}/nl?section=group&done=texts_saved"
    after = (await site.client.get("/g/demo")).text
    assert "Kies een moment; een gesprek duurt 30 minuten." in after
    english = (await site.client.get("/g/demo?lang=en")).text
    assert "Choose a day and time" in english  # the other language is untouched
    editor = (await site.client.get(saved.headers["location"])).text
    assert INTRO in editor


async def test_the_organisations_own_text_still_beats_the_platform_text(site: Site) -> None:
    await site.login_as(SUPER)
    await site.client.post(f"{TEXTS}/nl", data={"group.intro": INTRO}, headers=SAME_ORIGIN)
    await site.client.post(
        "/admin/organisations/demo/texts/nl",
        data={"group.intro": "Onze eigen tekst, {minutes} minuten."},
        headers=SAME_ORIGIN,
    )

    page = (await site.client.get("/g/demo")).text

    assert "Onze eigen tekst, 30 minuten." in page
    assert "Kies een moment" not in page


async def test_a_platform_text_is_escaped_on_the_participant_page(site: Site) -> None:
    await site.login_as(SUPER)

    await site.client.post(
        f"{TEXTS}/nl",
        data={"group.intro": "<script>alert(1)</script> {minutes}"},
        headers=SAME_ORIGIN,
    )

    page = (await site.client.get("/g/demo")).text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt; 30" in page


async def test_the_shipped_text_or_an_empty_field_brings_the_shipped_text_back(site: Site) -> None:
    await site.login_as(SUPER)
    await site.client.post(f"{TEXTS}/nl", data={"booked.text": "Eigen"}, headers=SAME_ORIGIN)
    assert "Eigen" in (await site.client.get(f"{TEXTS}/nl?section=booked")).text

    await site.client.post(f"{TEXTS}/nl", data={"booked.text": ""}, headers=SAME_ORIGIN)

    page = (await site.client.get(f"{TEXTS}/nl?section=booked")).text
    assert "Eigen tekst van het platform." not in page
    assert "We hebben u een e-mail gestuurd." in page


async def test_other_placeholders_are_refused_and_the_form_keeps_what_was_typed(
    site: Site,
) -> None:
    await site.login_as(SUPER)

    response = await site.client.post(
        f"{TEXTS}/nl",
        data={"group.intro": "Hoi {minutes} {ssn}", "_section": "group", "_page": "1", "_find": ""},
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 422
    assert 'href="#group.intro"' in response.text
    assert "Hoi {minutes} {ssn}" in response.text
    assert "{minutes}" in response.text  # the allowed placeholders are listed
    assert "Hoi {minutes} {ssn}" not in (await site.client.get("/g/demo")).text


async def test_a_query_in_the_return_address_cannot_add_parameters(site: Site) -> None:
    await site.login_as(SUPER)

    saved = await site.client.post(
        f"{TEXTS}/nl", data={"_find": "a&done=evil#x", "booked.text": "Eigen"}, headers=SAME_ORIGIN
    )

    assert saved.headers["location"] == f"{TEXTS}/nl?find=a%26done%3Devil%23x&done=texts_saved"


async def test_an_unknown_key_in_the_form_is_ignored(site: Site) -> None:
    await site.login_as(SUPER)

    saved = await site.client.post(
        f"{TEXTS}/nl", data={"no.such.key": "gekaapt", "admin.title": "x"}, headers=SAME_ORIGIN
    )

    assert saved.status_code == 303
    assert "gekaapt" not in (await site.client.get("/")).text


WRITES = (f"{TEXTS}/nl", f"{TEXTS}/nl/export", f"{TEXTS}/nl/import")
"""The routes of the text editor that change something."""


async def test_an_unknown_language_is_not_found(site: Site) -> None:
    await site.login_as(SUPER)

    assert (await site.client.get(f"{TEXTS}/xx")).status_code == 404
    assert (await site.client.post(f"{TEXTS}/xx", data={}, headers=SAME_ORIGIN)).status_code == 404
    assert (await site.client.post(f"{TEXTS}/xx/export", headers=SAME_ORIGIN)).status_code == 404


@pytest.mark.parametrize("principal", [ORG_ADMIN, GROUP_ADMIN, AUDITOR])
async def test_only_the_superuser_opens_or_changes_the_platform_texts(
    site: Site, principal
) -> None:  # type: ignore[no-untyped-def]
    await site.login_as(principal)

    for path in (TEXTS, f"{TEXTS}/nl"):
        assert (await site.client.get(path)).status_code == 403
    for path in (*WRITES, f"{TEXTS}/languages", f"{TEXTS}/languages/de/enable"):
        denied = await site.client.post(path, data={"booked.text": "x"}, headers=SAME_ORIGIN)
        assert denied.status_code == 403


async def test_a_change_needs_a_cross_site_safe_request(site: Site) -> None:
    await site.login_as(SUPER)

    for path in (*WRITES, f"{TEXTS}/languages", f"{TEXTS}/languages/de/enable"):
        response = await site.client.post(
            path, data={"booked.text": "x"}, headers={"sec-fetch-site": "cross-site"}
        )
        assert response.status_code == 403


async def test_a_change_needs_a_recent_login(site: Site) -> None:
    await site.login_as(SUPER)
    site.clock.advance(timedelta(minutes=30))
    await site.client.get(TEXTS)
    site.clock.advance(timedelta(minutes=31))

    for path in (  # the export reads, so it needs no fresh login
        f"{TEXTS}/nl",
        f"{TEXTS}/nl/import",
        f"{TEXTS}/languages",
        f"{TEXTS}/languages/de/enable",
    ):
        response = await site.client.post(path, data={"code": "de"}, headers=SAME_ORIGIN)
        assert response.status_code == 303, path
        assert response.headers["location"].startswith("/admin/login"), path
    assert (await site.client.get(TEXTS)).status_code == 200  # reading needs no fresh login
    assert "/admin/settings/texts/de" not in (await site.client.get(TEXTS)).text  # none added


async def test_a_change_is_audited_with_the_keys_and_never_the_text(site: Site) -> None:
    await site.login_as(SUPER)

    await site.client.post(f"{TEXTS}/en", data={"booked.title": "Confirm it"}, headers=SAME_ORIGIN)

    events = [(a, b, str(c)) for a, b, c, _ in await audit_events(site)]
    assert ("sub-super", "texts.global.manage", "success") in events
    assert all("Confirm it" not in str(event) for event in events)


async def test_the_export_is_a_po_file_of_every_key_that_reads_back_unchanged(site: Site) -> None:
    await site.login_as(SUPER)
    await site.client.post(f"{TEXTS}/en", data={"booked.title": "Confirm it"}, headers=SAME_ORIGIN)

    response = await site.client.post(f"{TEXTS}/en/export", headers=SAME_ORIGIN)

    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="texts-en.po"'
    assert response.headers["cache-control"] == "no-store"
    entries = parse_po(response.content)
    assert entries["booked.title"] == "Confirm it"  # the platform text is the text in effect
    shipped = load_catalogues()
    assert entries["group.intro"] == shipped["en"]["group.intro"]
    assert b"#. nl: " in response.content  # the Dutch text beside each text


async def test_an_import_stores_the_translated_lines_and_shows_them(site: Site) -> None:
    await site.login_as(SUPER)
    shipped = load_catalogues()["en"]

    response = await site.client.post(
        f"{TEXTS}/en/import",
        files={
            "file": (
                "texts-en.po",
                _po(("booked.title", "Done!"), ("booked.text", shipped["booked.text"])),
                "text/x-gettext-translation",
            )
        },
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 303, response.text
    assert response.headers["location"] == f"{TEXTS}/en?done=texts_imported&count=1"
    assert "1 teksten gewijzigd" in (await site.client.get(response.headers["location"])).text
    editor = (await site.client.get(f"{TEXTS}/en?section=booked")).text
    assert "Done!" in editor


async def test_an_import_with_one_bad_line_stores_nothing_and_names_the_key(site: Site) -> None:
    await site.login_as(SUPER)

    response = await site.client.post(
        f"{TEXTS}/en/import",
        files={
            "file": (
                "x.po",
                _po(("booked.title", "Fine"), ("group.intro", "No placeholder")),
                "text/plain",
            )
        },
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 422
    assert "group.intro" in response.text
    editor = (await site.client.get(f"{TEXTS}/en?section=booked")).text
    assert "Fine" not in editor


@pytest.mark.parametrize("data", [b"", b"garbage\nmsgid x", b"\xff\xfe\x00"])
async def test_a_file_that_is_not_a_po_file_is_refused(site: Site, data: bytes) -> None:
    await site.login_as(SUPER)

    response = await site.client.post(
        f"{TEXTS}/nl/import", files={"file": ("x.po", data, "text/plain")}, headers=SAME_ORIGIN
    )

    assert response.status_code == 422
    assert "geen geldig .po-bestand" in response.text


async def test_a_file_over_the_limit_is_refused(site: Site) -> None:
    await site.login_as(SUPER)
    limit = site.app.state.settings.text_import_max_mb * 1024 * 1024

    response = await site.client.post(
        f"{TEXTS}/nl/import",
        files={"file": ("x.po", b"x" * (limit + 1), "text/plain")},
        headers=SAME_ORIGIN,
    )

    assert response.status_code in (413, 422)


async def test_an_unknown_key_of_an_upload_is_shown_cut_to_the_width_of_the_key_column(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    key = "k" * 3000

    response = await site.client.post(
        f"{TEXTS}/en/import",
        files={"file": ("x.po", _po((key, "text")), "text/plain")},
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 422
    assert "k" * MAX_KEY_SHOWN in response.text
    assert "k" * (MAX_KEY_SHOWN + 1) not in response.text


async def test_a_search_finds_a_text_that_only_the_platform_has_saved(site: Site) -> None:
    await site.login_as(SUPER)
    await site.client.post(
        f"{TEXTS}/en",
        data={"booked.title": "Zebra crossing", "_section": "booked", "_page": "1", "_find": ""},
        headers=SAME_ORIGIN,
    )

    found = (await site.client.get(f"{TEXTS}/en?find=zebra+crossing")).text

    assert 'name="booked.title"' in found


# ---- languages added in the portal (ADR 0004 §7, step 4b) ---------------------------------------

LANGUAGES = f"{TEXTS}/languages"


async def _add_german(site: Site, autonym: str = "") -> None:
    await site.client.post(LANGUAGES, data={"code": "de", "autonym": autonym}, headers=SAME_ORIGIN)


async def test_the_overview_offers_adding_a_language_and_marks_the_shipped_ones(site: Site) -> None:
    await site.login_as(SUPER)

    page = (await site.client.get(TEXTS)).text

    assert f'action="{LANGUAGES}"' in page
    assert 'name="code"' in page
    assert 'name="autonym"' in page
    assert page.count("Altijd aan") == 2  # nl and en
    assert "0 van maximaal 10 talen" in page


async def test_a_new_language_starts_off_with_its_own_name_and_is_not_offered_to_visitors(
    site: Site,
) -> None:
    await site.login_as(SUPER)

    added = await site.client.post(
        LANGUAGES, data={"code": "DE", "autonym": ""}, headers=SAME_ORIGIN
    )

    assert added.status_code == 303
    assert added.headers["location"] == f"{TEXTS}?done=language_added"
    overview = (await site.client.get(added.headers["location"])).text
    assert "Deutsch" in overview
    assert f'action="{LANGUAGES}/de/enable"' in overview
    visitor = (await site.client.get("/g/demo")).text
    assert "Deutsch" not in visitor
    assert "lang=de" not in visitor
    assert 'lang="de"' not in (await site.client.get("/g/demo?lang=de")).text  # still Dutch


async def test_a_switched_on_language_is_chosen_served_and_filled_with_its_texts(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    await _add_german(site)
    await site.client.post(
        f"{TEXTS}/de",
        data={"group.intro": "Wählen Sie einen Termin; {minutes} Minuten."},
        headers=SAME_ORIGIN,
    )

    switched = await site.client.post(f"{LANGUAGES}/de/enable", headers=SAME_ORIGIN)

    assert switched.headers["location"] == f"{TEXTS}?done=language_enabled"
    page = (await site.client.get("/g/demo?lang=de")).text
    assert '<html lang="de"' in page
    assert "Wählen Sie einen Termin; 30 Minuten." in page
    assert "Deutsch" in page  # the language choice offers it, in its own name
    assert "Nederlands" in page
    # what is not translated yet shows the Dutch text, never a key
    assert "booking." not in page.replace("booking.form", "")


async def test_switching_a_language_off_serves_dutch_again_and_keeps_the_texts(site: Site) -> None:
    await site.login_as(SUPER)
    await _add_german(site)
    await site.client.post(
        f"{TEXTS}/de", data={"group.intro": "Termin, {minutes}."}, headers=SAME_ORIGIN
    )
    await site.client.post(f"{LANGUAGES}/de/enable", headers=SAME_ORIGIN)

    off = await site.client.post(f"{LANGUAGES}/de/disable", headers=SAME_ORIGIN)

    assert off.headers["location"] == f"{TEXTS}?done=language_disabled"
    assert '<html lang="nl"' in (await site.client.get("/g/demo?lang=de")).text
    editor = (await site.client.get(f"{TEXTS}/de?section=group")).text  # still editable
    assert "Termin, {minutes}." in editor


async def test_a_language_is_deleted_only_when_off_and_takes_its_texts(site: Site) -> None:
    await site.login_as(SUPER)
    await _add_german(site)
    await site.client.post(
        f"{TEXTS}/de", data={"group.intro": "Termin, {minutes}."}, headers=SAME_ORIGIN
    )
    await site.client.post(f"{LANGUAGES}/de/enable", headers=SAME_ORIGIN)

    refused = await site.client.post(f"{LANGUAGES}/de/remove", headers=SAME_ORIGIN)
    await site.client.post(f"{LANGUAGES}/de/disable", headers=SAME_ORIGIN)
    removed = await site.client.post(f"{LANGUAGES}/de/remove", headers=SAME_ORIGIN)

    assert refused.status_code == 409
    assert removed.headers["location"] == f"{TEXTS}?done=language_removed&count=1"
    assert 'href="/admin/settings/texts/de"' not in (await site.client.get(TEXTS)).text
    assert (await site.client.get(f"{TEXTS}/de")).status_code == 404


@pytest.mark.parametrize("code", ["", "xx", "deutsch", "../x", "nl", "en"])
async def test_a_code_that_is_unknown_or_taken_is_refused_on_the_form(
    site: Site, code: str
) -> None:
    await site.login_as(SUPER)

    refused = await site.client.post(
        LANGUAGES, data={"code": code, "autonym": ""}, headers=SAME_ORIGIN
    )

    assert refused.status_code == 422
    assert 'id="code-error"' in refused.text
    assert (await site.client.get(f"{TEXTS}/de")).status_code == 404


async def test_a_bad_name_is_refused_and_the_code_stays_in_the_form(site: Site) -> None:
    await site.login_as(SUPER)

    refused = await site.client.post(
        LANGUAGES, data={"code": "de", "autonym": "{Deutsch}"}, headers=SAME_ORIGIN
    )

    assert refused.status_code == 422
    assert 'id="autonym-error"' in refused.text
    assert 'value="de"' in refused.text


async def test_no_more_languages_than_the_setting_allows(site: Site) -> None:
    await site.login_as(SUPER)
    site.app.state.settings = site.app.state.settings.model_copy(update={"languages_max": 1})
    await _add_german(site)

    refused = await site.client.post(
        LANGUAGES, data={"code": "fr", "autonym": ""}, headers=SAME_ORIGIN
    )

    assert refused.status_code == 422
    assert "Er zijn al 1 talen toegevoegd" in refused.text


async def test_an_action_on_a_language_nobody_added_is_a_404(site: Site) -> None:
    await site.login_as(SUPER)

    for action in ("enable", "disable", "remove"):
        gone = await site.client.post(f"{LANGUAGES}/de/{action}", headers=SAME_ORIGIN)
        assert gone.status_code == 404
    assert (
        await site.client.post(f"{LANGUAGES}/de/destroy", headers=SAME_ORIGIN)
    ).status_code == 404
    shipped = await site.client.post(f"{LANGUAGES}/nl/disable", headers=SAME_ORIGIN)
    assert shipped.status_code == 404


async def test_a_language_change_is_audited_with_its_code_only(site: Site) -> None:
    await site.login_as(SUPER)
    await _add_german(site, "Mein Deutsch")
    await site.client.post(f"{LANGUAGES}/de/enable", headers=SAME_ORIGIN)

    rows = await audit_rows(site)
    details = [row[5] for row in reversed(rows) if row[5].startswith("language")]

    assert details == ["language.add:de", "language.enable:de"]


async def test_an_organisation_can_write_texts_in_a_language_that_is_on(site: Site) -> None:
    await site.login_as(SUPER)
    await _add_german(site)
    before = (await site.client.get("/admin/organisations/demo/texts/de")).status_code
    await site.client.post(f"{LANGUAGES}/de/enable", headers=SAME_ORIGIN)

    after = (await site.client.get("/admin/organisations/demo/texts/de")).status_code

    assert (before, after) == (404, 200)
