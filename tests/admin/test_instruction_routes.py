"""The instruction screen of the test call (ADR 0136 step 2): upload, remove, who may, audit."""

from app.admin.instruction_routes import _size
from tests.support.admin_site import OUTSIDER, SAME_ORIGIN, SUPER, Site, audit_log
from tests.support.instruction import MP4, TRANSCRIPT, VTT

PAGE = "/admin/organisations/demo/instruction"


def _upload(site: Site, locale: str, kind: str, data: bytes, name: str = "file"):  # noqa: ANN202
    return site.client.post(
        f"{PAGE}/{locale}/{kind}", files={"file": (name, data)}, headers=SAME_ORIGIN
    )


async def test_the_page_is_a_subtab_of_participants_with_a_card_per_language(site: Site) -> None:
    await site.login_as(SUPER)

    organisation = (await site.client.get("/admin/organisations/demo/branding")).text
    page = (await site.client.get(PAGE)).text

    assert f'href="{PAGE}"' in organisation  # reached from the branding tab's sub-tabs
    assert 'id="card-nl"' in page
    assert 'id="card-en"' in page
    assert "Nog niet zichtbaar" in page  # nothing stored yet
    assert 'type="file"' in page
    assert "autoplay" not in page


async def test_three_files_make_a_language_complete_and_are_audited(site: Site) -> None:
    await site.login_as(SUPER)

    for kind, data in (("video", MP4), ("captions", VTT), ("transcript", TRANSCRIPT)):
        response = await _upload(site, "nl", kind, data)
        assert response.status_code == 303
        assert response.headers["location"].startswith(f"{PAGE}?done=instruction_saved")

    page = (await site.client.get(PAGE)).text
    assert "Compleet" in page
    assert page.count("Opgeslagen") == 3
    assert (await site.client.get("/o/demo/instruction/nl/captions")).content == VTT
    details = [e.detail for e in await audit_log(site) if e.action == "branding.manage"]
    assert details == [
        "instruction.nl.video",
        "instruction.nl.captions",
        "instruction.nl.transcript",
    ]
    assert not any("Zet eerst" in detail for detail in details)  # never the content


async def test_a_wrong_file_is_refused_with_a_message_linked_to_its_input(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _upload(site, "nl", "video", b"MZ" + b"\x00" * 100, "setup.exe")

    assert response.status_code == 422
    assert 'href="#file-nl-video"' in response.text
    assert 'aria-describedby="file-nl-video-hint file-nl-video-error"' in response.text
    assert "MP4- of WebM-video" in response.text
    assert (await site.client.get("/o/demo/instruction/nl/video")).status_code == 404


async def test_removing_a_file_takes_the_language_back_to_the_text_instruction(site: Site) -> None:
    await site.login_as(SUPER)
    await _upload(site, "en", "transcript", TRANSCRIPT)

    removed = await site.client.post(f"{PAGE}/en/transcript/remove", headers=SAME_ORIGIN)

    assert removed.status_code == 303
    assert removed.headers["location"].startswith(f"{PAGE}?done=instruction_removed")
    assert (await site.client.get("/o/demo/instruction/en/transcript")).status_code == 404


async def test_an_unknown_language_or_kind_changes_nothing(site: Site) -> None:
    await site.login_as(SUPER)

    assert (await _upload(site, "de", "transcript", TRANSCRIPT)).status_code == 422
    assert (await _upload(site, "nl", "poster", TRANSCRIPT)).status_code == 422
    assert (
        await site.client.post(f"{PAGE}/de/video/remove", headers=SAME_ORIGIN)
    ).status_code == 422


async def test_an_admin_of_another_organisation_may_not_open_or_change_it(site: Site) -> None:
    await site.login_as(OUTSIDER)

    assert (await site.client.get(PAGE)).status_code == 403
    assert (await _upload(site, "nl", "transcript", TRANSCRIPT)).status_code == 403
    assert (
        await site.client.post(f"{PAGE}/nl/video/remove", headers=SAME_ORIGIN)
    ).status_code == 403
    assert (await site.client.get("/o/demo/instruction/nl/transcript")).status_code == 404


async def test_a_change_without_the_same_origin_header_is_refused(site: Site) -> None:
    await site.login_as(SUPER)

    response = await site.client.post(
        f"{PAGE}/nl/transcript",
        files={"file": ("t.txt", TRANSCRIPT)},
        headers={"sec-fetch-site": "cross-site"},
    )

    assert response.status_code == 403


def test_a_limit_that_is_not_whole_megabytes_is_shown_exactly() -> None:
    assert _size(20_000_000) == "20 MB"
    assert _size(1_500_000) == "1500 kB"
    assert _size(200_000) == "200 kB"
    assert _size(1_048_576) == "1048576 B"
