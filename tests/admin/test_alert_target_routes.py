"""Alert targets on Koppelingen and on an organisation's Kanalen page (ADR 0082 point 9)."""

from dataclasses import replace
from datetime import timedelta

from app.domain.alert_model import AlertChannelKind, AlertTarget
from tests.support.admin_site import (
    ORG_ADMIN,
    SAME_ORIGIN,
    SUPER,
    Site,
    audit_log,
    set_settings,
    site_uow,
)
from tests.support.domain import NOW
from tests.support.secret_markup import behind_replace, open_for_typing


async def _details(site: Site) -> list[str]:
    return [e.detail for e in await audit_log(site) if e.detail.startswith("alert_")]


async def test_a_platform_target_is_added_tested_and_removed(site: Site) -> None:
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/integrations")).text
    assert "Meldingen aan beheerders" in page
    assert 'action="/admin/integrations/alerts/targets"' in page
    added = await site.client.post(
        "/admin/integrations/alerts/targets",
        data={"kind": "email", "address": "ops@voorbeeld.nl", "min_level": "outage"},
        headers=SAME_ORIGIN,
    )
    assert added.headers["location"] == "/admin/integrations?done=alert_target_added#alerts"
    page = (await site.client.get("/admin/integrations")).text
    assert "<code>ops@voorbeeld.nl</code>" in page
    assert "Alleen storingen" in page
    target_id = page.split("/admin/integrations/alerts/targets/")[1].split("/")[0]
    tested = await site.client.post(
        f"/admin/integrations/alerts/targets/{target_id}/test", headers=SAME_ORIGIN
    )
    assert "done=alert_test" in tested.headers["location"]
    refused = await site.client.post(
        "/admin/integrations/alerts/targets",
        data={"kind": "email", "address": "not an address", "min_level": "warning"},
        headers=SAME_ORIGIN,
    )
    assert "done=alert_refused" in refused.headers["location"]
    removed = await site.client.post(
        f"/admin/integrations/alerts/targets/{target_id}/remove", headers=SAME_ORIGIN
    )
    assert "done=alert_target_removed" in removed.headers["location"]
    details = await _details(site)
    assert details[0] == f"alert_target.add,id:{target_id},kind:email"
    assert any(d.startswith(f"alert_target.test,id:{target_id},outcome:") for d in details)
    assert not any("ops@" in d for d in details)


async def test_an_organisations_targets_live_on_its_channels_page(site: Site) -> None:
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/organisations/demo/integrations")).text
    assert 'action="/admin/organisations/demo/integrations/alerts/targets"' in page
    assert "Webex-bot" in page
    empty = await site.client.post(
        "/admin/organisations/demo/integrations/alerts/bot", data={"token": ""}, headers=SAME_ORIGIN
    )
    assert "done=unchanged" in empty.headers["location"]  # an empty field removes nothing
    await site.login_as(ORG_ADMIN)
    refused = await site.client.post(
        "/admin/organisations/demo/integrations/alerts/targets",
        data={"kind": "email", "address": "ops@voorbeeld.nl", "min_level": "warning"},
        headers=SAME_ORIGIN,
    )
    assert refused.status_code == 403


async def test_a_bot_token_is_taken_as_typed_and_a_blank_one_changes_nothing(site: Site) -> None:
    await site.login_as(SUPER)
    bot = "/admin/organisations/demo/integrations/alerts/bot"
    token = "A" * 40

    blank = await site.client.post(bot, data={"token": "   "}, headers=SAME_ORIGIN)
    spaced = await site.client.post(bot, data={"token": f"{token} "}, headers=SAME_ORIGIN)
    saved = await site.client.post(bot, data={"token": token}, headers=SAME_ORIGIN)

    assert "done=unchanged" in blank.headers["location"]
    assert "done=alert_refused" in spaced.headers["location"]  # never trimmed into another
    assert "done=alert_bot_saved" in saved.headers["location"]


async def test_the_bot_token_reads_as_set_behind_replace_and_as_open_when_unset(site: Site) -> None:
    await site.login_as(SUPER)
    page_url = "/admin/organisations/demo/integrations"
    bot = f"{page_url}/alerts/bot"

    unset = (await site.client.get(page_url)).text
    await site.client.post(bot, data={"token": "A" * 40}, headers=SAME_ORIGIN)
    stored = (await site.client.get(page_url)).text

    assert open_for_typing(unset, "token")
    assert not behind_replace(unset, "token")
    assert behind_replace(stored, "token")
    assert not open_for_typing(stored, "token")
    assert "A" * 40 not in stored


async def _add_confirmed(site: Site, *addresses: str) -> None:
    async with site_uow(site).locked() as tx:
        for address in addresses:
            await tx.add_alert_target(
                AlertTarget(None, None, AlertChannelKind.EMAIL, address, confirmed_at=NOW)
            )


async def test_the_platform_card_proposes_the_first_superuser_and_counts_who_confirmed(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    async with site_uow(site).locked() as tx:
        member = await tx.get_staff(SUPER.subject)
        assert member is not None
        await tx.save_staff(replace(member, email="first@voorbeeld.nl", email_at=NOW))

    page = (await site.client.get("/admin/integrations")).text
    assert "Bevestigde ontvangers: 0 van de 2" in page
    assert '<input type="hidden" name="address" value="first@voorbeeld.nl">' in page

    await _add_confirmed(site, "first@voorbeeld.nl", "second@voorbeeld.nl")
    page = (await site.client.get("/admin/integrations")).text
    assert "Bevestigde ontvangers: 2 van de 2" in page
    until = NOW + timedelta(days=180)
    assert f"{until.day} " in page.split("Bevestigd</span>", 1)[1].split("</td>", 1)[0]
    assert 'type="hidden" name="address"' not in page
    organisation = (await site.client.get("/admin/organisations/demo/integrations")).text
    assert "Bevestigde ontvangers" not in organisation  # the platform's own finding


async def test_system_status_says_that_too_few_recipients_confirmed(site: Site) -> None:
    await site.login_as(SUPER)
    await _add_confirmed(site, "first@voorbeeld.nl")
    widget = (await site.client.get("/admin/overview/w/status")).text
    status = (await site.client.get("/admin/settings")).text
    assert "1 van de 2 bevestigd" in widget
    assert 'href="/admin/integrations#alerts"' in widget
    assert "Te weinig" in status

    await _add_confirmed(site, "second@voorbeeld.nl")
    assert (
        "Ontvangers van meldingen" not in (await site.client.get("/admin/overview/w/status")).text
    )
    assert "Te weinig" not in (await site.client.get("/admin/settings")).text


async def test_a_confirmation_lapses_after_the_period_of_the_setting(site: Site) -> None:
    await site.login_as(SUPER)
    await _add_confirmed(site, "first@voorbeeld.nl", "second@voorbeeld.nl")
    async with site_uow(site).locked() as tx:
        for stored in await tx.alert_targets_of(None):
            await tx.save_alert_question(replace(stored, confirmed_at=NOW - timedelta(days=31)))
    assert "2 van de 2" in (await site.client.get("/admin/integrations")).text
    set_settings(site, alert_recipient_confirm_days=30)
    page = (await site.client.get("/admin/integrations")).text
    assert "0 van de 2" in page
    assert "Bevestiging verlopen" in page
