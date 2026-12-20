"""*Koppelingen* of an organisation (ADR 0022, ADR 0131): SMTP and SMS, secrets, audit, steps."""

import re
import smtplib
from dataclasses import replace

import httpx
import pytest

from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.integrations import secret_box
from app.admin.channel_routes import (
    REASON_LABELS,
    RECORD_LABELS,
    SMS_PROVIDER_LABELS,
    VERDICT_LABELS,
    VERDICT_TONES,
)
from app.domain.channel_settings import SmsProvider
from app.domain.channels import ChannelKind
from app.domain.contact_center import ContactCenterKind
from app.domain.mail_domain import REASONS, Record, Verdict
from tests.fakes.smtp import FakeSmtpServer
from tests.support.admin_site import SAME_ORIGIN, SUPER, Site, audit_events, post_form
from tests.support.secret_markup import behind_replace, open_for_typing

PAGE = "/admin/organisations/demo/integrations"
SMTP = {
    "smtp_host": "smtp.demo.nl",
    "smtp_port": "587",
    "smtp_security": "starttls",
    "smtp_username": "afspraak",
    "smtp_credential": "Geheim-wachtwoord-123",  # gitleaks:allow (test value)
    "sender_address": "afspraak@demo.nl",
    "sender_name": "Acme Demo",
}
SMS = {
    "sms_provider": "webex_connect",
    "sms_api_base_url": "https://api.us.webexconnect.io",
    "sms_api_key": "service-key-abc",
    "sms_sender_id": "GemDemo",
    "sms_country_code": "31",
}


async def _post(site: Site, path: str, data: dict[str, str]) -> httpx.Response:
    return await post_form(site, f"{PAGE}/{path}", data)


def _overview_row(page: str, slug: str) -> list[str]:
    """Return the state words of one organisation's row on platform *Koppelingen*."""
    card = page[page.index('id="organisations"') :]
    card = card[: card.index("</section>")]
    row = card[card.index(f'href="/admin/organisations/{slug}/integrations"') :]
    row = row[: row.index("</tr>")]
    return re.findall(r'<span class="chip[^"]*">([^<]+)</span>', row)


async def test_integrations_page_links_every_organisation(site: Site) -> None:
    """ADR 0131 point 12: a row per organisation, a state per service, a link and no form."""
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/integrations")).text

    assert f'href="{PAGE}"' in page
    assert 'href="/admin/organisations/andere/integrations"' in page
    card = page[page.index('id="organisations"') :]
    card = card[: card.index("</section>")]
    for heading in ("Webex-verbinding", "Contactcenter", "E-mail (SMTP)", "Sms", "Webex-bot"):
        assert f'<th scope="col">{heading}</th>' in card
    assert len(_overview_row(page, "demo")) == 5
    assert _overview_row(page, "demo")[3] == "Niet gebruikt"
    assert "<form" not in card
    assert 'href="#organisations"' in page


def _card_chip(page: str, anchor: str) -> str:
    """Return the state word of the card ``anchor`` on the organisation's *Koppelingen*."""
    card = page[page.index(f'id="{anchor}"') :]
    found = re.search(r'<span class="chip[^"]*">([^<]+)</span>', card)
    assert found is not None
    return found.group(1)


async def test_the_cards_and_the_platform_overview_say_the_same(site: Site) -> None:
    """ADR 0131 points 10 and 12: one state per service, in the same words on both pages."""
    await site.login_as(SUPER)
    await _post(site, "email", SMTP)
    card = (await site.client.get(PAGE)).text
    overview = _overview_row((await site.client.get("/admin/integrations")).text, "demo")

    assert [_card_chip(card, a) for a in ("webex", "contact-center", "email", "sms")] == (
        overview[:4]
    )
    assert overview[2] == "Eigen verbinding"


@pytest.mark.parametrize("installation", [False, True])
async def test_a_cards_fallback_sentence_follows_its_chip(site: Site, installation: bool) -> None:
    """ADR 0131 point 10: "uses the installation's" only next to the chip that says so."""
    app = site.app
    settings, wired = app.state.settings, app.state.integrations
    if installation:
        app.state.settings = settings.model_copy(update={"smtp_host": "relay.demo.nl"})
        app.state.integrations = replace(wired, dispatchers={ContactCenterKind.WEBEX_CC: object()})
    await site.login_as(SUPER)
    try:
        page = (await site.client.get("/admin/organisations/andere/integrations")).text
    finally:
        app.state.settings, app.state.integrations = settings, wired
    cc, mail = _card_chip(page, "contact-center"), _card_chip(page, "email")

    assert cc == ("Via de installatie (tijdelijk)" if installation else "Niet gebruikt")
    assert mail == ("Via de installatie (standaard)" if installation else "Niet gebruikt")
    assert ("koppeling die voor de hele installatie" in page) is installation
    assert ("de standaardserver uit de installatie" in page) is installation


async def test_the_page_is_koppelingen_and_starts_with_the_order_of_testing(site: Site) -> None:
    """ADR 0131 points 9 and 11: one page, and each step links to the card that runs it."""
    await site.login_as(SUPER)
    page = (await site.client.get(PAGE)).text

    assert "<title>Koppelingen · " in page
    assert "Zo test u de koppelingen" in page
    assert "ander platform: de Webex-verbinding, de mailserver" in page  # the lead names every card
    for anchor in ("email", "sms", "contact-center", "alerts"):
        assert f'href="#{anchor}"' in page
        assert f'id="{anchor}"' in page
    steps = page[page.index('aria-labelledby="steps-heading"') :]
    steps = steps[: steps.index("</section>")]
    assert 'href="/admin/organisations/demo"' in steps  # per group: from the groups list


@pytest.mark.parametrize("query", ["", "?done=saved"])
async def test_the_old_address_redirects_to_koppelingen(site: Site, query: str) -> None:
    """ADR 0131 point 9: a bookmark or help link to *Kanalen* still finds the page."""
    await site.login_as(SUPER)

    response = await site.client.get(f"/admin/organisations/demo/channels{query}")

    assert response.status_code == 308
    assert response.headers["location"] == PAGE


@pytest.mark.parametrize(
    "rest", ["email", "email/test", "contact-center/webhook-secret", "alerts/targets/7/remove"]
)
async def test_a_form_from_a_page_opened_before_the_move_is_posted_again(
    site: Site, rest: str
) -> None:
    """ADR 0131 point 9: a 308 keeps the method and the form, so nothing is lost or done twice."""
    await site.login_as(SUPER)

    response = await site.client.post(
        f"/admin/organisations/demo/channels/{rest}", data={}, headers=SAME_ORIGIN
    )

    assert response.status_code == 308
    assert response.headers["location"] == f"{PAGE}/{rest}"


@pytest.mark.parametrize("rest", ["email/%2e%2e", "%2e%2e/groups", "email/", "Email"])
async def test_an_old_form_path_that_is_not_plain_segments_is_not_found(
    site: Site, rest: str
) -> None:
    await site.login_as(SUPER)

    response = await site.client.post(
        f"/admin/organisations/demo/channels/{rest}", data={}, headers=SAME_ORIGIN
    )

    assert response.status_code == 404


async def test_smtp_is_saved_and_the_password_never_shown(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "email", SMTP)

    assert response.status_code == 303
    assert response.headers["location"] == f"{PAGE}?done=saved"
    page = (await site.client.get(PAGE)).text
    assert 'value="smtp.demo.nl"' in page
    assert "Geheim-wachtwoord-123" not in page
    assert 'autocomplete="new-password"' in page
    assert ("sub-super", "integrations.manage", "success", "") in [
        (a, b, str(c), d) for a, b, c, d in await audit_events(site)
    ]
    listing = (await site.client.get("/admin/integrations")).text
    assert _overview_row(listing, "demo")[2] == "Eigen verbinding"

    # A blank password keeps the stored one; nothing else changed.
    again = await _post(site, "email", {**SMTP, "smtp_credential": ""})
    assert again.headers["location"] == f"{PAGE}?done=unchanged"


async def test_a_stored_password_reads_as_set_with_a_replace_control_not_an_empty_field(
    site: Site,
) -> None:
    """ADR 0135 point 1: a secret that exists is announced, and typing waits behind *Vervangen*."""
    await site.login_as(SUPER)

    before = (await site.client.get(PAGE)).text
    assert open_for_typing(before, "smtp_credential")
    assert not behind_replace(before, "smtp_credential")

    await _post(site, "email", SMTP)
    after = (await site.client.get(PAGE)).text

    assert behind_replace(after, "smtp_credential")
    assert not open_for_typing(after, "smtp_credential")
    assert 'class="chip chip--success">Eigen verbinding</span>' in after
    assert "Geheim-wachtwoord-123" not in after


async def test_an_api_key_is_required_only_while_none_is_stored(site: Site) -> None:
    """ADR 0135 point 1: a stored key is kept by a blank input, so the input is not required."""
    await site.login_as(SUPER)

    before = (await site.client.get(PAGE)).text
    assert re.search(r'<input id="sms_api_key"[^>]*\brequired\b', before)

    await _post(site, "sms", SMS)
    after = (await site.client.get(PAGE)).text

    assert behind_replace(after, "sms_api_key")
    assert not re.search(r'<input id="sms_api_key"[^>]*\brequired\b', after)


async def _stored_secret(site: Site, channel: ChannelKind) -> str | None:
    box = secret_box(site.app.state.settings)
    async with SqlUnitOfWork(site.app.state.engine, box).read() as tx:
        organisation = await tx.get_organisation("demo")
        assert organisation is not None
        return await tx.get_channel_secret(organisation.id, channel)


async def test_a_password_is_stored_exactly_as_typed_spaces_included(site: Site) -> None:
    # A provider password may start or end with a space; trimming it breaks the login later.
    await site.login_as(SUPER)
    password = " Geheim wachtwoord "  # gitleaks:allow (test value)

    await _post(site, "email", {**SMTP, "smtp_credential": password})

    assert await _stored_secret(site, ChannelKind.EMAIL) == password


@pytest.mark.parametrize("key", ["other-key ", "other-\u4e2d-key"])
async def test_an_api_key_a_header_cannot_carry_is_refused_and_the_rule_named(
    site: Site, key: str
) -> None:
    # The key travels in an HTTP header as ASCII, without outer spaces: say so instead of
    # storing another key or one that fails every message.
    await site.login_as(SUPER)
    await _post(site, "sms", SMS)

    refused = await _post(site, "sms", {**SMS, "sms_api_key": key})

    assert refused.status_code == 422
    assert 'href="#sms_api_key"' in refused.text
    assert "alleen de letters A–Z, cijfers en leestekens" in refused.text
    assert await _stored_secret(site, ChannelKind.SMS) == SMS["sms_api_key"]


async def test_a_blank_or_white_space_secret_keeps_the_stored_one(site: Site) -> None:
    await site.login_as(SUPER)
    await _post(site, "email", SMTP)
    await _post(site, "sms", SMS)

    email = await _post(site, "email", {**SMTP, "smtp_credential": "   "})
    sms = await _post(site, "sms", {**SMS, "sms_api_key": " "})

    assert email.headers["location"] == f"{PAGE}?done=unchanged"
    assert sms.headers["location"] == f"{PAGE}?done=unchanged"
    assert await _stored_secret(site, ChannelKind.EMAIL) == SMTP["smtp_credential"]
    assert await _stored_secret(site, ChannelKind.SMS) == SMS["sms_api_key"]


async def test_a_header_injection_in_the_sender_is_refused(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "email", {**SMTP, "sender_name": "Demo\r\nBcc: x@evil.nl"})

    assert response.status_code == 422
    assert 'href="#sender_name"' in response.text
    assert "Geheim-wachtwoord-123" not in response.text  # never echoed, not even on error


async def test_a_login_without_password_is_refused(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "email", {**SMTP, "smtp_credential": ""})

    assert response.status_code == 422
    assert 'href="#smtp_credential"' in response.text
    # A missing password says so; the length rule is for a password that was typed.
    assert "nodig bij een gebruikersnaam" in response.text
    assert "hoogstens 512 tekens" not in response.text


async def test_a_password_that_is_too_long_names_the_limit(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "email", {**SMTP, "smtp_credential": "x" * 513})

    assert response.status_code == 422
    assert 'href="#smtp_credential"' in response.text
    assert "hoogstens 512 tekens" in response.text


async def test_an_sms_gateway_without_api_key_says_it_is_missing(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "sms", {**SMS, "sms_api_key": ""})

    assert response.status_code == 422
    assert 'href="#sms_api_key"' in response.text
    assert "Die is altijd nodig" in response.text
    assert "hoogstens 512 tekens" not in response.text


async def test_sms_service_is_saved_and_removed(site: Site) -> None:
    await site.login_as(SUPER)

    saved = await _post(site, "sms", SMS)
    assert saved.headers["location"] == f"{PAGE}?done=saved"
    page = (await site.client.get(PAGE)).text
    assert 'value="GemDemo"' in page
    assert "service-key-abc" not in page

    removed = await site.client.post(f"{PAGE}/sms/remove", headers=SAME_ORIGIN)
    assert removed.headers["location"] == f"{PAGE}?done=removed"
    assert 'value="GemDemo"' not in (await site.client.get(PAGE)).text


async def test_an_http_gateway_is_refused(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "sms", {**SMS, "sms_api_base_url": "http://gateway.example"})

    assert response.status_code == 422
    assert 'href="#sms_api_base_url"' in response.text


async def test_an_unknown_sms_provider_is_refused(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "sms", {**SMS, "sms_provider": "unknown"})

    assert response.status_code == 422
    assert 'href="#sms_provider"' in response.text


def test_every_sms_provider_has_a_label() -> None:
    assert set(SMS_PROVIDER_LABELS) == set(SmsProvider)


TEST_MAIL = {"test_recipient": "beheer@demo.nl"}


async def test_a_test_email_is_sent_with_the_stored_settings(
    site: Site, smtp_server: FakeSmtpServer
) -> None:
    await site.login_as(SUPER)
    await _post(site, "email", SMTP)
    page = (await site.client.get(PAGE)).text
    assert 'action="/admin/organisations/demo/integrations/email/test"' in page

    response = await _post(site, "email/test", TEST_MAIL)

    assert response.status_code == 303
    assert response.headers["location"] == f"{PAGE}?done=test_sent"
    [smtp] = smtp_server.connections
    assert (smtp.host, smtp.port) == ("smtp.demo.nl", 587)
    assert smtp.calls == ["starttls", "login:afspraak", "quit"]
    mail = smtp.sent[0]
    assert mail["To"] == "beheer@demo.nl"
    assert mail["From"] == "Acme Demo <afspraak@demo.nl>"
    assert "OpenPlanner" in mail["Subject"]
    assert "Testbericht verstuurd" in (await site.client.get(response.headers["location"])).text
    actions = [b for _, b, _, _ in await audit_events(site)]
    assert actions.count("integrations.manage") == 2  # the save and the test (detail: domain test)


async def test_a_failed_test_email_says_why(site: Site, smtp_server: FakeSmtpServer) -> None:
    await site.login_as(SUPER)
    await _post(site, "email", SMTP)
    smtp_server.fail("login", smtplib.SMTPAuthenticationError(535, b"5.7.8 bad credentials"))

    response = await _post(site, "email/test", TEST_MAIL)

    assert response.status_code == 422
    assert 'href="#test_recipient"' in response.text
    assert "gebruikersnaam of wachtwoord" in response.text
    assert "bad credentials" not in response.text  # the server's own answer is never shown
    assert "Geheim-wachtwoord-123" not in response.text
    assert 'value="beheer@demo.nl"' in response.text  # the address is kept for a retry
    assert smtp_server.sent == []


async def test_a_test_email_needs_a_mail_server(site: Site, smtp_server: FakeSmtpServer) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "email/test", TEST_MAIL)

    assert response.status_code == 422
    assert "Er is geen mailserver ingesteld" in response.text
    assert smtp_server.connections == []


async def test_a_test_email_needs_a_valid_address(site: Site, smtp_server: FakeSmtpServer) -> None:
    await site.login_as(SUPER)
    await _post(site, "email", SMTP)

    response = await _post(site, "email/test", {"test_recipient": "a@b.nl\r\nBcc: x@evil.nl"})

    assert response.status_code == 422
    assert 'href="#test_recipient"' in response.text
    assert smtp_server.connections == []


DOMAIN_RECORDS: dict[str, tuple[str, ...] | None] = {
    "demo.nl": ("v=spf1 include:_spf.provider.example -all", "google-site-verification=x"),
    "s1._domainkey.demo.nl": ("v=DKIM1; k=rsa; p=MIGfMA0G",),
    "_dmarc.demo.nl": ("v=DMARC1; p=none; rua=mailto:dmarc@demo.nl",),
}


async def test_the_sender_domain_check_shows_one_verdict_per_record_adr_0073(site: Site) -> None:
    await site.login_as(SUPER)
    await _post(site, "email", {**SMTP, "dkim_selector": "s1", "reply_to_address": "info@demo.nl"})
    site.dns.records = DOMAIN_RECORDS

    response = await _post(site, "email/domain", {})

    assert response.status_code == 200
    page = response.text
    assert site.dns.asked == ["demo.nl", "s1._domainkey.demo.nl", "_dmarc.demo.nl"]
    assert "Resultaat voor demo.nl" in page
    assert page.count("In orde") == 2  # SPF and DKIM
    assert "Aandachtspunt" in page  # DMARC p=none, also the overall chip
    assert "p=none" in page  # explained in words
    assert "v=spf1" not in page  # never the record itself
    assert 'value="info@demo.nl"' in page
    assert 'value="s1"' in page
    assert ("sub-super", "integrations.manage", "success", "") in [
        (a, b, str(c), d) for a, b, c, d in await audit_events(site)
    ]
    assert "smtp.domain_check.warning" in (await site.client.get("/admin/audit")).text


async def test_the_sender_domain_check_needs_a_sender(site: Site) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "email/domain", {})

    assert response.status_code == 422
    assert 'href="#domain_check"' in response.text
    assert "niets te controleren" in response.text
    assert site.dns.asked == []


async def test_a_failed_lookup_is_reported_as_unknown_not_missing(site: Site) -> None:
    await site.login_as(SUPER)
    await _post(site, "email", SMTP)
    site.dns.records = {"demo.nl": None, "_dmarc.demo.nl": ("v=DMARC1; p=reject",)}

    page = (await _post(site, "email/domain", {})).text

    assert "Niet vast te stellen" in page
    assert "Niet gecontroleerd" in page  # DKIM without a selector
    assert "Ontbreekt" not in page


@pytest.mark.parametrize(
    ("field", "value"),
    [("reply_to_address", "geen-adres"), ("dkim_selector", "s 1")],
)
async def test_an_invalid_reply_address_or_selector_is_refused(
    site: Site, field: str, value: str
) -> None:
    await site.login_as(SUPER)

    response = await _post(site, "email", {**SMTP, field: value})

    assert response.status_code == 422
    assert f'href="#{field}"' in response.text


def test_every_verdict_record_and_reason_has_a_label() -> None:
    assert set(VERDICT_TONES) == set(Verdict)
    assert set(VERDICT_LABELS) == set(Verdict)
    assert set(RECORD_LABELS) == set(Record)
    assert set(REASON_LABELS) == REASONS
