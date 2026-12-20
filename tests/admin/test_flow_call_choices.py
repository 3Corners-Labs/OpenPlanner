"""A video flow's own choices of the call in the flow editor (ADR 0123 step 12).

The editor offers the client, the option next to the call page and (for the contact center) the
task kind only for a flow whose saved channel is video, each with "as the service" first. A
flow chooses the call page afresh only where its service could (the platform switch and the
guest check of point 17), and a conversation of its own needs the call page.
"""

from tests.admin.test_group_call_client import _check
from tests.support.admin_site import ORG_ADMIN, SUPER, Site, set_settings
from tests.support.flow_pages import BASE, create, save

CLIENT = "join_client"
OPTION = "embedded_call_webex_option"
TASK = "task_kind"
AT_THE_CONTACT_CENTER = {
    "interaction_kind": "video",
    "dispatch": "contact_center",
    "completion": "provider_event",
}


def _options(page: str, name: str) -> list[str]:
    select = page.split(f'name="{name}"', 1)[1].split("</select>", 1)[0]
    return [part.split('"', 1)[0] for part in select.split('<option value="')[1:]]


def _selected(page: str, name: str) -> str:
    select = page.split(f'name="{name}"', 1)[1].split("</select>", 1)[0]
    return select.split(" selected", 1)[0].rsplit('<option value="', 1)[1].split('"', 1)[0]


async def test_only_a_saved_video_flow_shows_the_choices_with_as_the_service_first(
    site: Site,
) -> None:
    await site.login_as(ORG_ADMIN)
    await create(site, interaction_kind="telephone", handling_action="call")
    assert f'name="{CLIENT}"' not in (await site.client.get(f"{BASE}/advies")).text

    await save(site, interaction_kind="video", dispatch="own_queue")
    page = (await site.client.get(f"{BASE}/advies?lang=en")).text

    assert _options(page, CLIENT) == ["", "browser", "choice"]  # the switch is off
    assert _options(page, OPTION) == ["", "hidden", "on_failure", "always"]
    assert f'name="{TASK}"' not in page  # the own queue makes no task
    assert "As the service (straight into the browser)" in page
    assert _selected(page, CLIENT) == ""

    await save(site, **AT_THE_CONTACT_CENTER)
    page = (await site.client.get(f"{BASE}/advies")).text
    assert _options(page, TASK) == ["", "form", "conversation"]


async def test_a_flow_chooses_the_call_page_only_where_its_service_could(site: Site) -> None:
    """Abuse case: a flow that gets the call page past the gate of its service."""
    await site.login_as(SUPER)
    await create(site, **AT_THE_CONTACT_CENTER)

    off = await save(site, **AT_THE_CONTACT_CENTER, **{CLIENT: "embedded"})
    set_settings(site, embedded_call_enabled=True)
    await _check(site, guest=False)
    unchecked = await save(site, **AT_THE_CONTACT_CENTER, **{CLIENT: "embedded"})

    for refused in (off, unchecked):
        assert refused.status_code == 422
        assert f'<a href="#{CLIENT}">' in refused.text
    page = (await site.client.get(f"{BASE}/advies")).text
    assert _selected(page, CLIENT) == ""

    await _check(site, guest=True)
    saved = await save(site, **AT_THE_CONTACT_CENTER, **{CLIENT: "embedded", OPTION: "always"})
    page = (await site.client.get(f"{BASE}/advies")).text
    assert saved.status_code == 303
    assert (_selected(page, CLIENT), _selected(page, OPTION)) == ("embedded", "always")

    await _check(site, guest=False)  # keeping it is no new choice
    kept = await save(site, **AT_THE_CONTACT_CENTER, **{CLIENT: "embedded", "label_nl": "Ander"})
    assert kept.status_code == 303


async def test_a_flows_conversation_is_refused_without_the_call_page(site: Site) -> None:
    await site.login_as(SUPER)
    await create(site, **AT_THE_CONTACT_CENTER)

    refused = await save(site, **AT_THE_CONTACT_CENTER, **{TASK: "conversation"})

    assert refused.status_code == 422
    assert f'<a href="#{TASK}">' in refused.text
    assert "vraagt de eigen pagina van de organisatie" in refused.text
    set_settings(site, embedded_call_enabled=True)
    await _check(site, guest=True)
    saved = await save(site, **AT_THE_CONTACT_CENTER, **{TASK: "conversation", CLIENT: "embedded"})
    assert saved.status_code == 303
    page = (await site.client.get(f"{BASE}/advies")).text
    assert _selected(page, TASK) == "conversation"


async def test_another_channel_drops_the_choices_of_the_call(site: Site) -> None:
    await site.login_as(ORG_ADMIN)
    await create(site, **AT_THE_CONTACT_CENTER)
    await save(site, **AT_THE_CONTACT_CENTER, **{OPTION: "always", TASK: "form"})

    moved = await save(
        site,
        interaction_kind="telephone",
        handling_action="call",
        dispatch="contact_center",
        completion="provider_event",
        **{OPTION: "always", TASK: "form"},
    )
    await save(site, **AT_THE_CONTACT_CENTER)
    page = (await site.client.get(f"{BASE}/advies")).text

    assert moved.status_code == 303
    assert (_selected(page, OPTION), _selected(page, TASK)) == ("", "")
