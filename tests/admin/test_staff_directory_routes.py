"""Staff management in the bundled identity provider from the portal (ADR 0095)."""

from collections.abc import AsyncIterator

import pytest

from app.config import Settings
from app.domain.staff_directory import DirectoryUser
from app.domain.web_transport import BUNDLED_IDP_DISCOVERY_URL
from tests.fakes.staff_directory import FakeStaffDirectory
from tests.support.admin_site import (
    AUDITOR,
    GROUP_ADMIN,
    ORG_ADMIN,
    SAME_ORIGIN,
    SUPER,
    Site,
    audit_rows,
    running_site,
)

P = "openplanner"


def input_tag(page: str, name: str) -> str:
    """The attributes of the input with id ``name``, to read its value and its error state."""
    return page.split(f'id="{name}"', 1)[1].split(">", 1)[0]


INVITE = {
    "email": "nina@example.test",
    "first_name": "Nina",
    "last_name": "Nieuw",
    "role": "org_admin",
    "place": "demo",
}


@pytest.fixture
async def managed(settings: Settings, admin_db: str) -> AsyncIterator[Site]:
    directory = FakeStaffDirectory(
        [
            DirectoryUser(
                "kc-mine",
                "a",
                "mine@example.test",
                "A",
                "B",
                True,
                frozenset({f"{P}:org_admin:demo"}),
                True,
            ),
        ]
    )
    async with running_site(settings, admin_db, directory=directory) as running:
        yield running


def far_person(managed: Site, email: str = "f@example.test") -> FakeStaffDirectory:
    """Add an organisation admin of another organisation; return the directory."""
    assert managed.directory is not None
    managed.directory.users["kc-far"] = DirectoryUser(
        "kc-far", "f", email, "F", "G", True, frozenset({f"{P}:org_admin:andere"})
    )
    return managed.directory


async def test_without_a_directory_the_screen_offers_no_actions(site: Site) -> None:
    await site.login_as(ORG_ADMIN)

    text = (await site.client.get("/admin/staff")).text
    redirect = await site.client.get("/admin/staff/invite")
    refused = await site.client.post("/admin/staff/invite", data=INVITE, headers=SAME_ORIGIN)

    assert "Medewerker uitnodigen" not in text
    assert redirect.status_code == 303, redirect.text[:400]
    assert refused.status_code == 422
    assert "niet beschikbaar" in refused.text


async def test_an_organisation_admin_sees_the_invite_button_and_the_pending_people(
    managed: Site,
) -> None:
    await managed.login_as(ORG_ADMIN)

    text = (await managed.client.get("/admin/staff")).text

    assert 'href="/admin/staff/invite"' in text
    assert "mine@example.test" in text
    assert "Uitgenodigd, nog niet ingelogd" in text
    assert "Inlognaam" in text


async def test_the_invite_form_renders(managed: Site) -> None:
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.get("/admin/staff/invite")

    assert response.status_code == 200
    assert "Uitnodiging versturen" in response.text


async def test_an_invitation_creates_the_person_with_the_role_and_mails_them(
    managed: Site,
) -> None:
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post("/admin/staff/invite", data=INVITE, headers=SAME_ORIGIN)

    assert response.status_code == 303
    assert managed.directory is not None
    created = next(u for u in managed.directory.users.values() if u.email == INVITE["email"])
    assert created.entitlements == {f"{P}:org_admin:demo"}
    assert managed.directory.mails[0][0] == created.id


async def test_an_invitation_to_something_that_is_no_address_is_explained_at_the_field(
    managed: Site,
) -> None:
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post(
        "/admin/staff/invite", data={**INVITE, "email": "nina.example.test"}, headers=SAME_ORIGIN
    )

    assert response.status_code == 422
    assert 'aria-invalid="true"' in input_tag(response.text, "email")
    assert "Vul een geldig e-mailadres in." in response.text
    assert managed.directory is not None
    assert not [u for u in managed.directory.users.values() if u.first_name == "Nina"]
    assert managed.directory.mails == []


async def test_an_organisation_admin_cannot_invite_into_another_organisation(
    managed: Site,
) -> None:
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post(
        "/admin/staff/invite", data={**INVITE, "place": "andere"}, headers=SAME_ORIGIN
    )

    assert response.status_code == 422
    assert managed.directory is not None
    assert all(u.email != INVITE["email"] for u in managed.directory.users.values())


async def test_an_organisation_admin_cannot_invite_a_superuser(managed: Site) -> None:
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post(
        "/admin/staff/invite",
        data={**INVITE, "role": "superuser", "place": ""},
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 422


async def test_the_superuser_invites_a_superuser(managed: Site) -> None:
    await managed.login_as(SUPER)

    response = await managed.client.post(
        "/admin/staff/invite",
        data={**INVITE, "role": "superuser", "place": ""},
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 303
    assert managed.directory is not None
    assert any(f"{P}:superuser" in u.entitlements for u in managed.directory.users.values())


@pytest.mark.parametrize("who", [GROUP_ADMIN, AUDITOR])
async def test_roles_without_the_right_are_refused_everywhere(managed: Site, who: object) -> None:
    await managed.login_as(who)  # type: ignore[arg-type]

    for path in (
        "/admin/staff/invite",
        "/admin/staff/directory/enabled",
        "/admin/staff/directory/reset",
        "/admin/staff/directory/email/form",
        "/admin/staff/directory/email",
        "/admin/staff/directory/grants/add",
        "/admin/staff/directory/grants/remove",
    ):
        response = await managed.client.post(
            path, data={"subject": "kc-mine", **INVITE}, headers=SAME_ORIGIN
        )
        assert response.status_code == 403, path
    assert (await managed.client.get("/admin/staff/invite")).status_code == 403


async def test_disable_and_reset_work_on_a_person_in_scope(managed: Site) -> None:
    await managed.login_as(ORG_ADMIN)

    off = await managed.client.post(
        "/admin/staff/directory/enabled",
        data={"subject": "kc-mine", "enabled": "no", "back": "/admin/staff"},
        headers=SAME_ORIGIN,
    )
    reset = await managed.client.post(
        "/admin/staff/directory/reset", data={"subject": "kc-mine"}, headers=SAME_ORIGIN
    )

    assert (off.status_code, reset.status_code) == (303, 303)
    assert managed.directory is not None
    assert not managed.directory.users["kc-mine"].enabled
    assert managed.directory.mails[0][0] == "kc-mine"


async def test_nobody_is_addressed_outside_their_scope(managed: Site) -> None:
    directory = far_person(managed)
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post(
        "/admin/staff/directory/enabled",
        data={"subject": "kc-far", "enabled": "no"},
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 200
    assert directory.users["kc-far"].enabled
    assert "f@example.test" not in response.text


EMAIL_FORM = "/admin/staff/directory/email/form"
EMAIL = "/admin/staff/directory/email"


async def test_the_list_of_invited_people_leads_to_the_form_that_changes_an_address(
    managed: Site,
) -> None:
    await managed.login_as(ORG_ADMIN)

    listed = (await managed.client.get("/admin/staff")).text
    form = await managed.client.post(
        EMAIL_FORM, data={"subject": "kc-mine", "back": "/admin/staff"}, headers=SAME_ORIGIN
    )

    assert f'action="{EMAIL_FORM}"' in listed
    assert form.status_code == 200
    assert '<h1 id="page-title">E-mailadres wijzigen</h1>' in form.text
    assert "mine@example.test" in form.text
    assert 'name="subject" value="kc-mine"' in form.text
    assert 'id="email" name="email"' in form.text


async def test_a_new_address_is_saved_unconfirmed_and_the_person_is_mailed(managed: Site) -> None:
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post(
        EMAIL,
        data={"subject": "kc-mine", "email": "nieuw@example.test", "back": "/admin/staff"},
        headers=SAME_ORIGIN,
    )
    listed = (await managed.client.get(response.headers["location"])).text

    assert response.status_code == 303
    assert response.headers["location"].split("?")[0] == "/admin/staff"
    assert "Het e-mailadres is gewijzigd" in listed
    assert managed.directory is not None
    changed = managed.directory.users["kc-mine"]
    assert (changed.email, changed.email_verified) == ("nieuw@example.test", False)
    assert [mail[0] for mail in managed.directory.mails] == ["kc-mine"]
    assert "nieuw@example.test" in listed
    assert "Nog niet bevestigd" in listed


@pytest.mark.parametrize(
    ("address", "message"),
    [("geen-adres", "Vul een geldig e-mailadres in."), ("far@example.test", "al in gebruik")],
)
async def test_a_refused_address_comes_back_at_its_field(
    managed: Site, address: str, message: str
) -> None:
    directory = far_person(managed, "far@example.test")
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post(
        EMAIL,
        data={"subject": "kc-mine", "email": address, "back": "/admin/staff"},
        headers=SAME_ORIGIN,
    )

    assert response.status_code == 422
    field = input_tag(response.text, "email")
    assert 'aria-invalid="true"' in field
    assert f'value="{address}"' in field
    assert message in response.text
    assert directory.users["kc-mine"].email == "mine@example.test"


async def test_the_address_of_someone_outside_the_scope_is_neither_shown_nor_changed(
    managed: Site,
) -> None:
    directory = far_person(managed, "far@example.test")
    await managed.login_as(ORG_ADMIN)

    form = await managed.client.post(EMAIL_FORM, data={"subject": "kc-far"}, headers=SAME_ORIGIN)
    change = await managed.client.post(
        EMAIL, data={"subject": "kc-far", "email": "nieuw@example.test"}, headers=SAME_ORIGIN
    )

    assert (form.status_code, change.status_code) == (200, 200)
    assert "niet gevonden binnen uw bereik" in form.text
    assert "niet gevonden binnen uw bereik" in change.text
    assert "far@example.test" not in form.text + change.text
    assert "nieuw@example.test" not in change.text
    assert directory.users["kc-far"].email == "far@example.test"
    assert directory.mails == []


async def test_the_address_of_someone_who_also_works_elsewhere_is_not_offered(
    managed: Site,
) -> None:
    """Abuse case: the address is where the reset goes; such a person is the superuser's."""
    assert managed.directory is not None
    managed.directory.users["kc-both"] = DirectoryUser(
        "kc-both",
        "b",
        "both@example.test",
        "B",
        "C",
        True,
        frozenset({f"{P}:agent:demo/demo", f"{P}:agent:andere/andere"}),
    )
    await managed.login_as(ORG_ADMIN)
    body = {"subject": "kc-both", "back": "/admin/staff"}

    form = await managed.client.post(EMAIL_FORM, data=body, headers=SAME_ORIGIN)
    change = await managed.client.post(
        EMAIL, data={**body, "email": "nieuw@example.test"}, headers=SAME_ORIGIN
    )

    assert (form.status_code, change.status_code) == (403, 403)
    assert managed.directory.users["kc-both"].email == "both@example.test"
    denied = [row for row in await audit_rows(managed) if row[2] == "denied"]
    assert [(row[0], row[4], row[5]) for row in denied] == [
        (ORG_ADMIN.subject, "demo", "directory.email_changed:kc-both"),
        (ORG_ADMIN.subject, "demo", "directory.email_changed:kc-both"),
    ]


async def test_an_admin_changes_the_own_address(managed: Site) -> None:
    """The one change to oneself: it gives no rights and the user name keeps working."""
    assert managed.directory is not None
    managed.directory.users[ORG_ADMIN.subject] = DirectoryUser(
        ORG_ADMIN.subject,
        "o",
        "own@example.test",
        "O",
        "A",
        True,
        frozenset({f"{P}:org_admin:demo"}),
    )
    await managed.login_as(ORG_ADMIN)
    own = {"subject": ORG_ADMIN.subject, "back": "/admin/staff"}

    changed = await managed.client.post(
        EMAIL, data={**own, "email": "nieuw@example.test"}, headers=SAME_ORIGIN
    )
    disabled = await managed.client.post(
        "/admin/staff/directory/enabled", data={**own, "enabled": "no"}, headers=SAME_ORIGIN
    )

    assert (changed.status_code, disabled.status_code) == (303, 403)
    assert managed.directory.users[ORG_ADMIN.subject].email == "nieuw@example.test"
    assert managed.directory.users[ORG_ADMIN.subject].enabled


async def test_a_confirmation_that_was_not_sent_is_said_and_can_be_sent_again(
    managed: Site,
) -> None:
    assert managed.directory is not None
    await managed.login_as(ORG_ADMIN)
    form = {"subject": "kc-mine", "email": "nieuw@example.test", "back": "/admin/staff"}
    managed.directory.mail_fails = True

    failed = await managed.client.post(EMAIL, data=form, headers=SAME_ORIGIN)
    managed.directory.mail_fails = False
    again = await managed.client.post(EMAIL, data=form, headers=SAME_ORIGIN)

    assert failed.status_code == 422
    assert "De e-mail kon niet worden verstuurd" in failed.text
    assert managed.directory.users["kc-mine"].email == "nieuw@example.test"
    assert again.status_code == 303
    assert (
        "De e-mail met de link is verstuurd."
        in (await managed.client.get(again.headers["location"])).text
    )
    assert [mail[0] for mail in managed.directory.mails] == ["kc-mine"]


async def test_a_cross_site_post_does_not_change_an_address(managed: Site) -> None:
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post(
        EMAIL,
        data={"subject": "kc-mine", "email": "nieuw@example.test"},
        headers={"sec-fetch-site": "cross-site"},
    )

    assert response.status_code == 403
    assert managed.directory is not None
    assert managed.directory.users["kc-mine"].email == "mine@example.test"


@pytest.mark.parametrize("back", ["https://evil.example/", "//evil.example", "/admin/staff/1/../x"])
async def test_a_foreign_back_falls_back_to_the_staff_list(managed: Site, back: str) -> None:
    """The form's ``back`` is the redirect after an action and the link of its refusal page."""
    far_person(managed)
    await managed.login_as(ORG_ADMIN)

    done = await managed.client.post(
        "/admin/staff/directory/enabled",
        data={"subject": "kc-mine", "enabled": "no", "back": back},
        headers=SAME_ORIGIN,
    )
    refused = await managed.client.post(
        "/admin/staff/directory/enabled",
        data={"subject": "kc-far", "enabled": "no", "back": back},
        headers=SAME_ORIGIN,
    )

    assert done.headers["location"].split("?")[0] == "/admin/staff"
    assert '<a href="/admin/staff">' in refused.text
    assert "evil" not in refused.text


async def test_a_cross_site_post_is_refused(managed: Site) -> None:
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.post(
        "/admin/staff/directory/enabled",
        data={"subject": "kc-mine", "enabled": "no"},
        headers={"sec-fetch-site": "cross-site"},
    )

    assert response.status_code == 403
    assert managed.directory is not None
    assert managed.directory.users["kc-mine"].enabled


BUNDLED_ADMIN_URL = "http://172.31.240.4:8080/admin/realms/openplanner"


@pytest.fixture
async def half_connected(settings: Settings, admin_db: str) -> AsyncIterator[Site]:
    """The bundled provider with its admin URL but without the directory secret (ADR 0106)."""
    half = settings.model_copy(update={"keycloak_admin_url": BUNDLED_ADMIN_URL})
    async with running_site(half, admin_db) as running:
        yield running


async def test_a_half_connected_bundled_provider_names_what_is_missing(
    half_connected: Site,
) -> None:
    """ADR 0106 point 3: the actions are not hidden in silence."""
    await half_connected.login_as(ORG_ADMIN)

    text = (await half_connected.client.get("/admin/staff")).text

    assert "niet volledig gekoppeld" in text
    assert "KEYCLOAK_DIRECTORY_CLIENT_SECRET" in text
    assert 'href="/admin/staff/invite"' not in text


async def test_only_who_could_manage_staff_reads_the_notice(half_connected: Site) -> None:
    await half_connected.login_as(AUDITOR)

    text = (await half_connected.client.get("/admin/staff")).text

    assert "niet volledig gekoppeld" not in text


async def test_another_provider_gets_no_notice(site: Site) -> None:
    """A provider without a directory by design (ADR 0095 point 1) lacks nothing."""
    await site.login_as(ORG_ADMIN)

    text = (await site.client.get("/admin/staff")).text

    assert "niet volledig gekoppeld" not in text
    assert "antwoordt niet" not in text


async def test_an_unreachable_directory_is_said_not_an_error_page(managed: Site) -> None:
    assert managed.directory is not None
    managed.directory.fail = "failed"
    await managed.login_as(ORG_ADMIN)

    response = await managed.client.get("/admin/staff")

    assert response.status_code == 200
    assert "antwoordt niet" in response.text
    assert 'href="/admin/staff/invite"' not in response.text


async def test_system_status_shows_the_directory_state(managed: Site, half_connected: Site) -> None:
    await managed.login_as(SUPER)
    await half_connected.login_as(SUPER)

    connected = (await managed.client.get("/admin/settings")).text
    incomplete = (await half_connected.client.get("/admin/settings")).text

    assert "Medewerkerbeheer" in connected
    assert "Gekoppeld: medewerkers worden in het portaal beheerd" in connected
    assert "op de server ontbreekt KEYCLOAK_DIRECTORY_CLIENT_SECRET" in incomplete


async def test_the_invitation_takes_a_typed_user_name_and_explains_a_wrong_one(
    managed: Site,
) -> None:
    """ADR 0106 point 6: the form shows the format and links a refusal to the field."""
    await managed.login_as(ORG_ADMIN)
    form = (await managed.client.get("/admin/staff/invite")).text

    wrong = await managed.client.post(
        "/admin/staff/invite", data={**INVITE, "user_name": "nina nieuw"}, headers=SAME_ORIGIN
    )
    right = await managed.client.post(
        "/admin/staff/invite", data={**INVITE, "user_name": "NNieuw"}, headers=SAME_ORIGIN
    )

    assert "naam@organisatie.openplanner.internal" in form
    assert wrong.status_code == 422
    assert 'id="user_name" name="user_name"' in wrong.text
    assert 'aria-invalid="true"' in input_tag(wrong.text, "user_name")
    assert "alleen kleine letters" in wrong.text
    assert right.status_code == 303
    assert managed.directory is not None
    created = next(u for u in managed.directory.users.values() if u.email == INVITE["email"])
    assert created.username == "nnieuw@demo.openplanner.internal"


async def test_the_user_name_is_shown_next_to_the_address(managed: Site) -> None:
    """ADR 0106 point 7: an admin sees the name to log in with, not only the address."""
    await managed.login_as(ORG_ADMIN)
    await managed.client.post(
        "/admin/staff/invite", data={**INVITE, "user_name": "nnieuw"}, headers=SAME_ORIGIN
    )

    text = (await managed.client.get("/admin/staff")).text

    assert "<code>nnieuw@demo.openplanner.internal</code>" in text
    assert "nina@example.test" in text


@pytest.fixture
async def bundled_login(settings: Settings, admin_db: str) -> AsyncIterator[Site]:
    """The platform's login is the bundled provider's realm (ADR 0095 point 6)."""
    update = {"oidc_discovery_url": BUNDLED_IDP_DISCOVERY_URL}
    async with running_site(settings.model_copy(update=update), admin_db) as running:
        yield running


@pytest.fixture
async def own_login(settings: Settings, admin_db: str) -> AsyncIterator[Site]:
    """The platform's login is an organisation-style provider at its own host."""
    update = {
        "oidc_discovery_url": "https://login.example.test/realms/x/.well-known/openid-configuration",
        "oidc_issuer": "https://login.example.test/realms/x",
    }
    async with running_site(settings.model_copy(update=update), admin_db) as running:
        yield running


async def test_system_status_says_the_platform_provider_is_the_bundled_one(
    bundled_login: Site,
) -> None:
    await bundled_login.login_as(SUPER)

    text = (await bundled_login.client.get("/admin/settings")).text

    assert "Identiteitsprovider van het platform" in text
    assert "meegeleverde identiteitsprovider" in text


async def test_system_status_names_an_own_provider_by_its_host_and_hides_the_console_hint(
    own_login: Site,
) -> None:
    await own_login.login_as(SUPER)

    text = (await own_login.client.get("/admin/settings")).text

    assert "login.example.test" in text
    assert "beheerconsole" not in text


async def test_the_superuser_is_told_where_the_bundled_console_is_opened(
    bundled_login: Site,
) -> None:
    """ADR 0126 closed the public console: the portal points to the runbook, not to a link."""
    await bundled_login.login_as(SUPER)

    text = (await bundled_login.client.get("/admin/settings")).text

    assert "beheerconsole" in text
    assert "/idp/admin" not in text


async def test_without_a_discovery_address_system_status_says_no_provider(site: Site) -> None:
    await site.login_as(SUPER)

    text = (await site.client.get("/admin/settings")).text

    assert "Geen identiteitsprovider ingesteld" in text


async def test_the_console_hint_is_the_superusers_alone(bundled_login: Site) -> None:
    """An admin who can read System status but not manage it sees the provider, not the hint."""
    await bundled_login.login_as(AUDITOR)

    text = (await bundled_login.client.get("/admin/settings")).text

    assert "meegeleverde identiteitsprovider" in text
    assert "beheerconsole" not in text


async def test_a_malformed_issuer_does_not_break_system_status(
    settings: Settings, admin_db: str
) -> None:
    update = {
        "oidc_discovery_url": "https://login.example.test/realms/x/.well-known/openid-configuration",
        "oidc_issuer": "https://[login.example.test/realms/x",
    }
    async with running_site(settings.model_copy(update=update), admin_db) as running:
        await running.login_as(SUPER)

        response = await running.client.get("/admin/settings")

    assert response.status_code == 200
    assert "Een eigen identiteitsprovider" in response.text


async def test_a_directory_without_a_login_provider_is_not_called_the_bundled_one(
    settings: Settings, admin_db: str
) -> None:
    """Without OIDC_DISCOVERY_URL nobody can log in: status names no provider, shows no hint."""
    update = {
        "keycloak_admin_url": BUNDLED_ADMIN_URL,
        "oidc_issuer": "https://login.example.test/realms/x",
    }
    async with running_site(settings.model_copy(update=update), admin_db) as running:
        await running.login_as(SUPER)

        text = (await running.client.get("/admin/settings")).text

    assert "Geen identiteitsprovider ingesteld" in text
    assert "beheerconsole" not in text
