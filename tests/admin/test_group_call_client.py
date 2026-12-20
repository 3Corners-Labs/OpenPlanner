"""The call page chosen on the group settings form (ADR 0123 step 6a).

``embedded`` is a third value of ``join_client``. It is offered only while the platform switch
``embedded_call_enabled`` is on (a group that holds it keeps it on the list), and choosing it is
refused until the latest service-app check minted a guest token. The service's option for a way into
the video platform shows wherever ``embedded`` is offered or held; its first choice, "as the
organisation", is the default and stores nothing. Group edit rights guard all of it, and the audit
event names the changed fields and no value.
"""

from datetime import UTC, datetime

from app.adapters.db.reports import ReportStore
from app.adapters.diagnostics import CheckResult
from app.adapters.service_app_check import report_body
from app.domain.call_page import OtherWayOffer
from app.domain.guest_access import GUEST_PROBE
from app.domain.integration_check import SERVICE_APP_REPORT, organisation_service_app_report
from app.domain.scheduling import Group, JoinClient
from tests.support.admin_site import (
    ORG_ADMIN,
    OUTSIDER,
    SAME_ORIGIN,
    SUPER,
    Site,
    audit_log,
    set_settings,
    site_uow,
)
from tests.support.group_settings import SETTINGS_FORM, save_settings

GROUP = "/admin/groups/demo"
CLIENT = "join_client"
OPTION = "embedded_call_webex_option"
NOW = datetime(2026, 1, 1, tzinfo=UTC)


async def _check(site: Site, *, guest: bool | None, name: str = SERVICE_APP_REPORT) -> None:
    """Store a service-app check: with the guest line passed or failed, or without one.

    ``name`` is the installation's check by default, or an organisation's own (ADR 0131).
    """
    lines = [CheckResult("GET /meetings", 200, True, "")]
    if guest is not None:
        lines.append(CheckResult(GUEST_PROBE, 200 if guest else 403, guest, "scope"))
    await ReportStore(site.app.state.engine).put(name, report_body(lines, wxcc_checked=False), NOW)


async def _own_connection(site: Site) -> None:
    """Give the group's organisation a complete Webex connection of its own (ADR 0131)."""
    saved = await site.client.post(
        "/admin/organisations/demo/integrations/webex",
        data={
            "wx_client_id": "Webex-client",
            "wx_client_secret": "webex-secret-value",
            "wx_refresh_token": "webex-refresh-value",
            "wx_api_base_url": "",
        },
        headers=SAME_ORIGIN,
    )
    assert saved.status_code == 303


async def _stored(site: Site) -> Group:
    async with site_uow(site).read() as tx:
        group = await tx.get_group("demo")
    assert group is not None
    return group


def _options(page: str, name: str = CLIENT) -> list[str]:
    select = page.split(f'name="{name}"', 1)[1].split("</select>", 1)[0]
    return [part.split('"', 1)[0] for part in select.split('<option value="')[1:]]


async def _embedded(site: Site, option: str | None = None) -> None:
    """Choose ``embedded`` the way an admin does, with the switch on and the check passed."""
    set_settings(site, embedded_call_enabled=True)
    await _check(site, guest=True)
    await save_settings(
        site, {**SETTINGS_FORM, CLIENT: "embedded", **({OPTION: option} if option else {})}
    )


# --- what the form offers ---------------------------------------------------------------------


async def test_the_form_offers_two_clients_while_the_switch_is_off(site: Site) -> None:
    await site.login_as(SUPER)

    page = (await site.client.get(f"{GROUP}/settings")).text

    assert _options(page) == ["browser", "choice"]
    assert f'name="{OPTION}"' not in page


async def test_the_form_offers_the_organisations_own_page_while_the_switch_is_on(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    set_settings(site, embedded_call_enabled=True)

    page = (await site.client.get(f"{GROUP}/settings?lang=en")).text

    assert _options(page) == ["browser", "choice", "embedded"]
    assert "In the organisation&#39;s own page" in page or "In the organisation's own page" in page
    assert "Service App check on Integrations" in page  # the check has not run yet
    # the option is there wherever embedded is offered; "as the organisation" is first and chosen
    assert _options(page, OPTION) == ["", "hidden", "on_failure", "always"]
    assert '<option value="" selected' in page
    assert "As the organisation (now: never)" in page


# --- choosing it ------------------------------------------------------------------------------


async def test_embedded_is_refused_with_a_plain_sentence_until_the_guest_check_passed(
    site: Site,
) -> None:
    """Abuse case: a group saved as embedded without a passed check."""
    await site.login_as(SUPER)
    set_settings(site, embedded_call_enabled=True)
    for guest in (None, False):  # never run with the switch on; run and refused by the platform
        await _check(site, guest=guest)

        response = await save_settings(site, {**SETTINGS_FORM, "name": "X", CLIENT: "embedded"})

        assert response.status_code == 422
        assert f'<a href="#{CLIENT}">' in response.text
        assert "voer eerst de controle" in response.text
        stored = await _stored(site)
        assert stored.join_client is JoinClient.BROWSER
        assert stored.name != "X"  # nothing at all was saved


async def test_an_organisation_on_its_own_connection_may_choose_embedded_on_its_own_check(
    site: Site,
) -> None:
    """Seen on the test host: the organisation's own check minted a guest, the platform's did not.

    Its guests are minted with its own tokens (ADR 0131 point 4), so its own check is the one
    that counts.
    """
    await site.login_as(SUPER)
    set_settings(site, embedded_call_enabled=True)
    await _own_connection(site)
    await _check(site, guest=False)
    await _check(site, guest=True, name=organisation_service_app_report(1))

    page = (await site.client.get(f"{GROUP}/settings?lang=en")).text
    saved = await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded"})

    assert "Integrations tab" not in page  # no note: the check that counts has passed
    assert saved.headers["location"] == f"{GROUP}/settings?done=saved"
    assert (await _stored(site)).join_client is JoinClient.EMBEDDED


async def test_an_organisation_on_its_own_connection_is_refused_on_its_own_failed_check(
    site: Site,
) -> None:
    """Abuse case: the platform's check minted a guest, the one that mints its guests did not."""
    await site.login_as(SUPER)
    set_settings(site, embedded_call_enabled=True)
    await _own_connection(site)
    await _check(site, guest=True)
    await _check(site, guest=False, name=organisation_service_app_report(1))

    response = await save_settings(site, {**SETTINGS_FORM, "name": "X", CLIENT: "embedded"})
    page = (await site.client.get(f"{GROUP}/settings?lang=en")).text

    assert response.status_code == 422
    assert f'<a href="#{CLIENT}">' in response.text
    assert "tabblad Koppelingen van de organisatie" in response.text  # where the counted check runs
    assert "on the organisation&#39;s Integrations tab" in page or (
        "on the organisation's Integrations tab" in page
    )
    stored = await _stored(site)
    assert stored.join_client is JoinClient.BROWSER
    assert stored.name != "X"  # nothing at all was saved


async def test_embedded_submitted_while_the_switch_is_off_is_refused(site: Site) -> None:
    """Abuse case: a crafted post cannot choose a value the page does not offer."""
    await site.login_as(SUPER)
    await _check(site, guest=True)

    response = await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded"})

    assert response.status_code == 422
    assert (await _stored(site)).join_client is JoinClient.BROWSER


async def test_embedded_is_saved_and_audited_once_the_check_minted_a_guest(site: Site) -> None:
    await site.login_as(SUPER)
    set_settings(site, embedded_call_enabled=True)
    await _check(site, guest=True)

    saved = await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded"})

    assert saved.headers["location"] == f"{GROUP}/settings?done=saved"
    assert (await _stored(site)).join_client is JoinClient.EMBEDDED
    page = (await site.client.get(f"{GROUP}/settings")).text
    assert '<option value="embedded" selected' in page
    assert f'name="{OPTION}"' in page  # now the option shows
    detail = (await audit_log(site, limit=5))[-1].detail
    assert CLIENT in detail
    assert "embedded" not in detail  # the field names, never a value


async def test_a_nonsense_client_is_refused(site: Site) -> None:
    await site.login_as(SUPER)
    set_settings(site, embedded_call_enabled=True)

    response = await save_settings(site, {**SETTINGS_FORM, CLIENT: "popup"})

    assert response.status_code == 422
    assert f'<a href="#{CLIENT}">' in response.text


# --- holding it -------------------------------------------------------------------------------


async def test_a_held_embedded_choice_stays_on_the_list_and_says_what_the_switch_does(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    await _embedded(site)
    set_settings(site, embedded_call_enabled=False)

    page = (await site.client.get(f"{GROUP}/settings?lang=en")).text

    assert _options(page) == ["browser", "choice", "embedded"]
    assert '<option value="embedded" selected' in page
    assert "Participants of this group go to Webex for now" in page
    assert f'name="{OPTION}"' in page  # held, so the option stays editable


async def test_saving_another_setting_never_resets_a_held_choice_or_asks_for_the_check(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    await _embedded(site)
    set_settings(site, embedded_call_enabled=False)
    await _check(site, guest=False)  # the check has failed since; keeping it is no new choice

    saved = await save_settings(site, {**SETTINGS_FORM, "name": "Y", CLIENT: "embedded"})

    assert saved.headers["location"] == f"{GROUP}/settings?done=saved"
    assert (await _stored(site)).join_client is JoinClient.EMBEDDED


# --- the service's option ---------------------------------------------------------------------


async def test_the_option_is_saved_with_the_group_and_shown_back(site: Site) -> None:
    await site.login_as(SUPER)
    await _embedded(site)

    await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded", OPTION: "on_failure"})

    assert (await _stored(site)).embedded_call_webex_option is OtherWayOffer.ON_FAILURE
    page = (await site.client.get(f"{GROUP}/settings")).text
    assert _options(page, OPTION) == ["", "hidden", "on_failure", "always"]
    assert '<option value="on_failure" selected' in page


async def _organisation_says(site: Site, value: str) -> None:
    """Set the organisation's value of the option and let the running process read it."""
    saved = await site.client.post(
        "/admin/organisations/demo/settings/embedded_call_webex_option",
        data={"value": value},
        headers=SAME_ORIGIN,
    )
    assert saved.status_code == 303
    await site.app.state.live_settings.refresh()


async def test_a_service_without_a_value_follows_its_organisation_and_says_what_that_is(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    await _embedded(site)
    await _organisation_says(site, "always")

    page = (await site.client.get(f"{GROUP}/settings?lang=en")).text

    assert (await _stored(site)).embedded_call_webex_option is None
    assert '<option value="" selected' in page  # nothing pinned
    assert "As the organisation (now: always, also before joining)" in page


async def test_a_save_that_did_not_touch_the_option_never_pins_the_organisations_value(
    site: Site,
) -> None:
    """The form is rendered with its first choice selected, so posting it back changes nothing."""
    await site.login_as(SUPER)
    await _embedded(site)
    await _organisation_says(site, "on_failure")

    await save_settings(site, {**SETTINGS_FORM, "name": "Q", CLIENT: "embedded", OPTION: ""})

    stored = await _stored(site)
    assert stored.name == "Q"
    assert stored.embedded_call_webex_option is None  # still follows, so a later change reaches it


async def test_choosing_as_the_organisation_again_takes_the_services_own_value_away(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    await _embedded(site, "always")

    await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded", OPTION: ""})

    assert (await _stored(site)).embedded_call_webex_option is None


async def test_a_posted_option_is_ignored_where_its_select_was_not_shown(site: Site) -> None:
    """Abuse case: the switch is off and the group does not hold ``embedded``."""
    await site.login_as(SUPER)

    saved = await save_settings(site, {**SETTINGS_FORM, "name": "R", OPTION: "always"})
    refused = await save_settings(site, {**SETTINGS_FORM, OPTION: "sometimes"})

    assert saved.status_code == 303
    assert refused.status_code == 303  # not read, so not refused
    assert (await _stored(site)).embedded_call_webex_option is None


async def test_the_option_is_there_before_embedded_is_chosen_and_hidden_when_not_offered(
    site: Site,
) -> None:
    await site.login_as(SUPER)

    off = (await site.client.get(f"{GROUP}/settings")).text  # the switch is off, nothing held
    set_settings(site, embedded_call_enabled=True)
    on = (await site.client.get(f"{GROUP}/settings")).text

    assert f'name="{OPTION}"' not in off
    assert f'name="{OPTION}"' in on  # no second save is needed to reach it


async def test_a_held_choice_whose_check_failed_gets_its_own_sentence(site: Site) -> None:
    await site.login_as(SUPER)
    await _embedded(site)
    await _check(site, guest=False)  # the scope was revoked since

    held = (await site.client.get(f"{GROUP}/settings?lang=en")).text
    await save_settings(site, {**SETTINGS_FORM, CLIENT: "browser"})
    free = (await site.client.get(f"{GROUP}/settings?lang=en")).text

    assert "latest Service App check could not create a guest" in held
    assert "can be chosen once" not in held  # the sentence for a choice not yet made
    assert "can be chosen once" in free


async def test_a_value_that_is_no_option_is_refused(site: Site) -> None:
    await site.login_as(SUPER)
    await _embedded(site)

    response = await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded", OPTION: "sometimes"})

    assert response.status_code == 422
    assert f'<a href="#{OPTION}">' in response.text


async def test_a_form_without_the_option_keeps_what_the_service_has(site: Site) -> None:
    await site.login_as(SUPER)
    await _embedded(site, "always")

    await save_settings(site, {**SETTINGS_FORM, "name": "Z", CLIENT: "embedded"})  # an older page

    assert (await _stored(site)).embedded_call_webex_option is OtherWayOffer.ALWAYS


async def test_leaving_embedded_keeps_the_option_for_later(site: Site) -> None:
    await site.login_as(SUPER)
    await _embedded(site, "always")

    await save_settings(site, {**SETTINGS_FORM, CLIENT: "browser"})

    stored = await _stored(site)
    assert stored.join_client is JoinClient.BROWSER
    assert stored.embedded_call_webex_option is OtherWayOffer.ALWAYS


# --- who may --------------------------------------------------------------------------------


async def test_the_organisations_admin_may_change_the_choice_and_the_option(site: Site) -> None:
    """The option is a service's setting under ``group.edit``, not only the platform's."""
    await site.login_as(ORG_ADMIN)
    set_settings(site, embedded_call_enabled=True)
    await _check(site, guest=True)

    saved = await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded"})
    again = await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded", OPTION: "always"})

    assert saved.headers["location"] == f"{GROUP}/settings?done=saved"
    assert again.headers["location"] == f"{GROUP}/settings?done=saved"
    assert (await _stored(site)).embedded_call_webex_option is OtherWayOffer.ALWAYS


async def test_a_manager_of_another_group_cannot_change_it(site: Site) -> None:
    """Abuse case: the choice is guarded by the group's own edit right."""
    await site.login_as(OUTSIDER)
    set_settings(site, embedded_call_enabled=True)
    await _check(site, guest=True)

    response = await save_settings(site, {**SETTINGS_FORM, CLIENT: "embedded", OPTION: "always"})

    assert response.status_code in (302, 303, 403, 404)
    stored = await _stored(site)
    assert stored.join_client is JoinClient.BROWSER
    assert stored.embedded_call_webex_option is None
