"""The Webex card's webhook buttons on an organisation's *Koppelingen* (ADR 0131 points 8, 11)."""

from dataclasses import replace

from sqlalchemy import update

from app.adapters.db.models import GroupRow
from app.adapters.webhook_selftest import Delivery, Outcome
from app.admin.webex_routes import worse
from app.domain.contact_center import Registration
from tests.fakes.integrations import FakeWebexRegistrar
from tests.support.admin_site import ORG_ADMIN, SAME_ORIGIN, SUPER, Site, audit_rows
from tests.support.contact_center_site import FORM as CC_FORM
from tests.support.contact_center_site import PAGE
from tests.support.contact_center_site import _registrar as contact_center_registrar
from tests.support.webex_site import connect_webex

HOST = "host@voorbeeld.nl"


def _platform(site: Site, outcome: Registration = Registration.REGISTERED) -> FakeWebexRegistrar:
    """Put a fake in place of the organisation's Webex webhooks: nobody talks to Webex here."""
    fake = FakeWebexRegistrar(outcome)
    state = site.app.state
    state.integrations = replace(state.integrations, webex_webhooks=fake)
    return fake


async def _with_a_host(site: Site) -> None:
    async with site.app.state.engine.begin() as conn:
        await conn.execute(update(GroupRow).values(video_host_email=HOST))


async def _post(site: Site, path: str) -> str:
    response = await site.client.post(f"{PAGE}/webex/{path}", headers=SAME_ORIGIN)
    assert response.status_code == 303
    return response.headers["location"]


async def test_the_card_shows_the_address_and_the_buttons_but_never_the_secret(site: Site) -> None:
    await connect_webex(site)
    secret = (await site.app.state.webex_connections.webhook_secrets(1)).current

    page = (await site.client.get(PAGE)).text

    assert "/webhooks/webex/demo</code>" in page
    for action in ("register", "webhook-secret", "registrations-check", "delivery-test"):
        assert f'action="{PAGE}/webex/{action}"' in page
    assert secret not in page


async def test_registering_creates_the_missing_webhooks_for_the_groups_hosts(site: Site) -> None:
    fake = _platform(site)
    await connect_webex(site)

    without = await _post(site, "register")
    await _with_a_host(site)
    registered = await _post(site, "register")

    assert without.endswith("done=webex_webhooks_not_ready#webex")  # no host account yet
    assert registered.endswith("done=webex_webhooks_registered#webex")
    assert fake.calls == [(1, "demo", (HOST,))]
    assert ("sub-super", "demo", "webex_connection.register,outcome:registered") in [
        (actor, organisation, detail)
        for actor, _, _, _, organisation, detail in await audit_rows(site)
    ]


async def test_a_refused_registration_is_said_not_hidden(site: Site) -> None:
    _platform(site, Registration.REFUSED)
    await connect_webex(site)
    await _with_a_host(site)

    assert (await _post(site, "register")).endswith("done=webex_webhooks_failed#webex")


async def test_a_new_secret_is_made_and_the_webhooks_are_updated_in_place(site: Site) -> None:
    fake = _platform(site)
    await connect_webex(site)
    await _with_a_host(site)
    before = await site.app.state.webex_connections.webhook_secrets(1)

    location = await _post(site, "webhook-secret")

    after = await site.app.state.webex_connections.webhook_secrets(1)
    assert location.endswith("done=webex_secret_rotated#webex")
    assert after.current != before.current
    assert after.previous == before.current
    assert fake.calls == [(1, "demo", (HOST,))]
    page = (await site.client.get(PAGE)).text
    assert 'id="webex-previous-until"' in page
    assert after.current not in page


async def test_without_a_connection_nothing_is_rotated_or_registered(site: Site) -> None:
    fake = _platform(site)
    await site.login_as(SUPER)

    assert (await _post(site, "webhook-secret")).endswith("done=webex_refused#webex")
    assert (await _post(site, "register")).endswith("done=webex_refused#webex")
    assert fake.calls == []


async def test_the_registration_check_and_the_delivery_test_are_run_and_audited(
    site: Site,
) -> None:
    fake = _platform(site)
    fake.deliveries = [Delivery("webex/demo", True, 204, Outcome.DELIVERED)]
    await connect_webex(site)
    await _with_a_host(site)

    listed = await _post(site, "registrations-check")
    tested = await _post(site, "delivery-test")

    assert listed.endswith("done=checked#webex")
    assert tested.endswith("done=checked#webex")
    assert fake.checks == [(1, "demo", (HOST,))]
    assert fake.tests == [(1, "demo")]
    events = [(a, o, d) for _, a, _, d, o, _ in await audit_rows(site)]
    assert ("integration.registrations_check", "demo", "current") in events
    assert ("integration.delivery_test", "demo", "passed") in events


async def test_a_check_without_a_complete_connection_says_it_did_not_run(site: Site) -> None:
    fake = _platform(site)
    fake.listing = None
    fake.deliveries = None
    await connect_webex(site)

    assert (await _post(site, "registrations-check")).endswith("done=webex_not_ready#webex")
    assert (await _post(site, "delivery-test")).endswith("done=webex_not_ready#webex")


async def test_an_organisation_admin_may_not_use_the_buttons(site: Site) -> None:
    fake = _platform(site)
    await site.login_as(ORG_ADMIN)

    for action in ("register", "webhook-secret", "registrations-check", "delivery-test"):
        response = await site.client.post(f"{PAGE}/webex/{action}", headers=SAME_ORIGIN)
        assert response.status_code == 403
    assert (fake.calls, fake.checks, fake.tests) == ([], [], [])


async def test_a_contact_center_signed_in_with_the_connection_is_registered_by_the_same_button(
    site: Site,
) -> None:
    """ADR 0131 point 2: the subscription is renewed too; its refusal is not hidden."""
    fake = _platform(site)
    organisations = contact_center_registrar(site)
    await connect_webex(site)
    await _with_a_host(site)
    form = {k: v for k, v in CC_FORM.items() if k in ("cc_kind", "cc_api_base_url")}
    await site.client.post(f"{PAGE}/contact-center", data=form, headers=SAME_ORIGIN)
    organisations.registered.clear()
    organisations.outcome = Registration.REFUSED

    location = await _post(site, "register")

    assert fake.calls == [(1, "demo", (HOST,))]
    assert organisations.registered == [(1, "demo")]  # the subscription was renewed
    assert location.endswith("done=webex_webhooks_failed#webex")  # and its refusal is shown


def test_the_confirmation_shows_a_failure_and_never_hides_a_made_subscription() -> None:
    done, failed, refused = Registration.REGISTERED, Registration.FAILED, Registration.REFUSED
    unready = Registration.NOT_READY

    assert worse(done, None) is done
    assert worse(unready, done) is done  # no host account yet, the subscription was made
    assert worse(done, refused) is refused
    assert worse(failed, done) is failed
    assert worse(unready, unready) is unready
