"""The authorisation matrix test (CLAUDE.md, ADR 0014).

Every role × every admin route × own and other organisation/group, against an expectation
table written by hand from HANDOVER §6 (``EXPECTED`` in ``tests/support/authorization_matrix.py``).
It must not be derived from the implementation.

The sweeps over role × route carry the ``matrix`` marker: they run in the merge queue and on a
pull request labelled ``ci:full``, not on every push (ADR 0058). The structural tests at the
end of this file run everywhere, so a route without a permission is still caught at once.

A request that changes nothing shares one app per worker, each case in a browser of its own
(ADR 0058 point 6): every read (GET) and every write the portal refuses or rejects (403, 404, 422
and the like), and the same in the maintenance sweep, in a second app with maintenance on. A
write that goes ahead (it answers 200 or 303) can change what the next case sees, so it gets an
app of its own, on a database copied from the seeded template.
"""

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio

from app.admin.authz import RequirePermission
from app.admin.routes import PUBLIC_ADMIN_PATHS
from app.config import Settings
from app.domain.authorization import Principal
from app.domain.maintenance import MaintenanceReason
from app.domain.maintenance_service import MaintenanceService
from app.web.route_dependencies import guards
from tests.support.admin_site import SAME_ORIGIN, Site, running_site
from tests.support.authorization_matrix import EXPECTED, ROLES
from tests.support.database import seeded_database
from tests.support.routes import all_routes, scoped_routes
from tests.support.settings import settings_for

CASES = [
    (role, key.split(" ", 1)[0], path, status)
    for key, routes in EXPECTED.items()
    for path, by_role in routes.items()
    for role, status in by_role.items()
]


GOES_AHEAD = frozenset({200, 303})
"""The answers of a request that went ahead: a page, or the redirect after a change."""


def changes_nothing(case: tuple[str, str, str, int]) -> bool:
    """Whether a case leaves the app as it was: a read, or a write that is refused or rejected."""
    return case[1] == "GET" or case[3] not in GOES_AHEAD


READS = [case for case in CASES if case[1] == "GET"]
REFUSED_WRITES = [case for case in CASES if case[1] != "GET" and changes_nothing(case)]
CHANGING_WRITES = [case for case in CASES if not changes_nothing(case)]
shared_loop = pytest.mark.asyncio(loop_scope="module")
"""The cases that share an app share the event loop it runs on."""


def settings_on_seeded_copy(tmp_path_factory: pytest.TempPathFactory, name: str) -> Settings:
    """Settings on a copy of the seeded database; made outside the event loop (Alembic)."""
    directory = tmp_path_factory.mktemp(name)
    with pytest.MonkeyPatch.context() as patch:
        database = seeded_database(directory, patch, name)
    return settings_for(directory).model_copy(update={"database_url": database})


@pytest.fixture(scope="module")
def read_settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """Settings for the app of the reads and the refused writes."""
    return settings_on_seeded_copy(tmp_path_factory, "matrix")


@pytest.fixture(scope="module")
def maintenance_settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    """Settings for the app of the maintenance sweep."""
    return settings_on_seeded_copy(tmp_path_factory, "maintenance")


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def read_site(read_settings: Settings) -> AsyncIterator[Site]:
    """One app for every read and every refused write of the sweep."""
    async with running_site(read_settings, read_settings.database_url) as running:
        yield running


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def maintenance_site(maintenance_settings: Settings) -> AsyncIterator[Site]:
    """One app with maintenance on, for the requests of the sweep that change nothing."""
    async with running_site(maintenance_settings, maintenance_settings.database_url) as running:
        await maintenance_on(running)
        yield running


@pytest.mark.matrix
@shared_loop
@pytest.mark.parametrize(("role", "method", "path", "status"), READS)
async def test_matrix_reads(
    read_site: Site, role: str, method: str, path: str, status: int
) -> None:
    await assert_answers(read_site, role, method, path, status)


@pytest.mark.matrix
@shared_loop
@pytest.mark.parametrize(("role", "method", "path", "status"), REFUSED_WRITES)
async def test_matrix_refused_writes(
    read_site: Site, role: str, method: str, path: str, status: int
) -> None:
    await assert_answers(read_site, role, method, path, status)


@pytest.mark.matrix
@pytest.mark.parametrize(("role", "method", "path", "status"), CHANGING_WRITES)
async def test_matrix_changing_writes(
    site: Site, role: str, method: str, path: str, status: int
) -> None:
    assert await answer(site, role, method, path) == status, (role, method, path)


async def assert_answers(site: Site, role: str, method: str, path: str, status: int) -> None:
    """Assert the status of an empty request as ``role``, logged in in a browser of its own."""
    browser = site.browser()
    async with browser.client:
        assert await answer(browser, role, method, path) == status, (role, method, path)


async def answer(site: Site, role: str, method: str, path: str) -> int:
    """Log in as ``role`` and return the status of an empty request to ``path``."""
    await site.login_as(ROLES[role])
    if method == "GET":
        return (await site.client.get(path)).status_code
    return (await site.client.post(path, headers=SAME_ORIGIN)).status_code


# Maintenance (ADR 0038 §2-3), written out by hand from the ADR's table: while it is on, only
# these changes go ahead, and only for the superuser. Integrations (SMTP, SMS, the test mail),
# updates, the switch itself and "Koppeling controleren" (maintenance_safe).
WRITABLE_IN_MAINTENANCE = frozenset(
    {
        "POST /admin/organisations/{org}/integrations/email",
        "POST /admin/organisations/{org}/integrations/email/test",
        "POST /admin/organisations/{org}/integrations/email/domain",
        "POST /admin/organisations/{org}/integrations/sms",
        "POST /admin/organisations/{org}/integrations/{channel}/remove",
        "POST /admin/updates/check",
        "POST /admin/updates/update",
        "POST /admin/updates/restore",
        "POST /admin/updates/requests/{request_id}/cancel",
        "POST /admin/updates/snooze",
        "POST /admin/maintenance/on",
        "POST /admin/maintenance/off",
        "POST /admin/groups/{slug}/check",
        "POST /admin/integrations/service-app-check",
        "POST /admin/integrations/registrations-check",
        "POST /admin/integrations/delivery-test",
        # ADR 0082 point 9: an organisation's alert targets fall under integrations.manage, which
        # stays writable for the superuser during maintenance (a repaired channel is tested).
        "POST /admin/organisations/{org}/integrations/alerts/targets",
        "POST /admin/organisations/{org}/integrations/alerts/targets/{target_id}/remove",
        "POST /admin/organisations/{org}/integrations/alerts/targets/{target_id}/test",
        "POST /admin/organisations/{org}/integrations/alerts/bot",
        # ADR 0131 point 1: the organisation's Webex connection and its check, the same right.
        "POST /admin/organisations/{org}/integrations/webex",
        "POST /admin/organisations/{org}/integrations/webex/check",
        "POST /admin/organisations/{org}/integrations/webex/delete",
        # ADR 0131 points 7, 8 and 11: its webhooks, their secret, pause and checks.
        "POST /admin/organisations/{org}/integrations/webex/webhooks",
        "POST /admin/organisations/{org}/integrations/webex/webhook-secret",
        "POST /admin/organisations/{org}/integrations/webex/inbound",
        "POST /admin/organisations/{org}/integrations/webex/registrations-check",
        "POST /admin/organisations/{org}/integrations/webex/delivery-test",
        # ADR 0032 point 9: the organisation's contact-center connection, integrations.manage.
        "POST /admin/organisations/{org}/integrations/contact-center",
        "POST /admin/organisations/{org}/integrations/contact-center/webhook-secret",
        "POST /admin/organisations/{org}/integrations/contact-center/message-secret",
        "POST /admin/organisations/{org}/integrations/contact-center/inbound",
        "POST /admin/organisations/{org}/integrations/contact-center/delete",
        # ADR 0132 step 1: comparing with the tenant reads only, under integrations.manage.
        "POST /admin/organisations/{org}/integrations/contact-center/provisioning",
        # ADR 0132 step 2: Apply and the prefix, the same right as the rest of the card.
        "POST /admin/organisations/{org}/integrations/contact-center/provisioning/apply",
        # ADR 0132 step 4: Remove, the same right, behind the switch and the typed prefix.
        "POST /admin/organisations/{org}/integrations/contact-center/provisioning/remove",
        "POST /admin/organisations/{org}/integrations/contact-center/prefix",
        # ADR 0131 point 9: only sends a form from the old address on to the routes above.
        "POST /admin/organisations/{org}/channels/{rest:path}",
    }
)


def in_maintenance(key: str, role: str, status: int) -> int:
    """The expected status while maintenance is on: the matrix refuses first (403); of what
    it allows, only the writable changes of the superuser go ahead; the rest is 503."""
    if status == 403 or key.startswith("GET "):
        return status
    if key in WRITABLE_IN_MAINTENANCE and role == "superuser":
        return status
    return 503


def maintenance_relevant(key: str, role: str, status: int) -> bool:
    """Whether a case says something maintenance changes (ADR 0038: every endpoint once).

    The superuser runs every endpoint, which covers each one once and every writable change.
    Of the other roles, a POST the matrix allows must now get 503, and "no role" on every POST
    proves the matrix refuses (403) before maintenance does. A GET or a refused POST of
    another role answers exactly as in ``test_matrix``, which runs those cases already.
    """
    if role == "superuser":
        return True
    if not key.startswith("POST "):
        return False
    return status != 403 or role == "no role"


MAINTENANCE_CASES = [
    (role, key.split(" ", 1)[0], path, in_maintenance(key, role, status))
    for key, routes in EXPECTED.items()
    for path, by_role in routes.items()
    for role, status in by_role.items()
    if maintenance_relevant(key, role, status)
]


MAINTENANCE_UNCHANGED = [case for case in MAINTENANCE_CASES if changes_nothing(case)]
MAINTENANCE_CHANGING = [case for case in MAINTENANCE_CASES if not changes_nothing(case)]


@pytest.mark.matrix
@shared_loop
@pytest.mark.parametrize(("role", "method", "path", "status"), MAINTENANCE_UNCHANGED)
async def test_matrix_during_maintenance(
    maintenance_site: Site, role: str, method: str, path: str, status: int
) -> None:
    await assert_answers(maintenance_site, role, method, path, status)


@pytest.mark.matrix
@pytest.mark.parametrize(("role", "method", "path", "status"), MAINTENANCE_CHANGING)
async def test_matrix_changing_writes_during_maintenance(
    site: Site, role: str, method: str, path: str, status: int
) -> None:
    await maintenance_on(site)

    assert await answer(site, role, method, path) == status, (role, method, path)


def test_writable_routes_exist() -> None:
    assert WRITABLE_IN_MAINTENANCE <= set(EXPECTED)


def test_the_maintenance_sweep_covers_every_endpoint_and_every_allowed_change() -> None:
    swept = {(role, path) for role, _, path, _ in MAINTENANCE_CASES}
    every_path = {path for routes in EXPECTED.values() for path in routes}
    allowed_posts = {
        (role, path)
        for key, routes in EXPECTED.items()
        if key.startswith("POST ")
        for path, by_role in routes.items()
        for role, status in by_role.items()
        if status != 403
    }

    assert {path for role, path in swept if role == "superuser"} == every_path
    assert allowed_posts <= swept


async def maintenance_on(site: Site) -> None:
    """Switch maintenance on as the host would (``python -m app.cli maintenance on``)."""
    app = site.app
    service: MaintenanceService = app.state.maintenance_service
    await service.switch_on_host("host-cli", MaintenanceReason.OTHER)


GET_PATHS = [p for key, routes in EXPECTED.items() if key.startswith("GET ") for p in routes]


@pytest.mark.matrix
@shared_loop
@pytest.mark.parametrize("path", GET_PATHS)
async def test_anonymous_visitors_are_sent_to_the_login(read_site: Site, path: str) -> None:
    async with read_site.browser().client as anonymous:
        response = await anonymous.get(path)

    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/login?next=/admin")


def test_every_admin_route_declares_one_permission_and_is_in_the_table(site: Site) -> None:
    app = site.app
    routes = [r for r in all_routes(app.routes) if r.path.startswith("/admin")]
    protected = {
        f"{method} {r.path}": r
        for r in routes
        if r.path not in PUBLIC_ADMIN_PATHS
        for method in r.methods
    }

    assert set(protected) == set(EXPECTED), "admin route missing from the matrix test"
    for path, route in protected.items():
        assert len(guards(route, RequirePermission)) == 1, (
            f"{path} must declare exactly one permission"
        )
    for path in PUBLIC_ADMIN_PATHS:
        assert not any(guards(r, RequirePermission) for r in routes if r.path == path), path


def test_expectations_cover_every_role(site: Site) -> None:
    for routes in EXPECTED.values():
        for by_role in routes.values():
            assert set(by_role) == set(ROLES)
    assert all(isinstance(p, Principal) for p in ROLES.values())


# WP-B2 (TEN-01): a route that addresses an organisation or a group is checked before release,
# automatically. Admin routes sit in EXPECTED with a case that refuses an administrator of
# the other organisation. The routes below it are open to participants by design: they answer
# for the slug in the path and are proved tenant by tenant in test_tenant_isolation_concurrent.
PUBLIC_SCOPED = frozenset(
    {
        "GET /api/v1/widget/{org}/{group}/",
        "GET /api/v1/widget/{org}/{group}/availability",
        "OPTIONS /api/v1/widget/{org}/{group}/bookings",
        "POST /api/v1/widget/{org}/{group}/bookings",
        # ADR 0032 point 10: the platform calls it, verified by the organisation's own secret.
        "POST /webhooks/contact-center/{kind}/{org}",
        # ADR 0124 point 15: the same, with the secret of the message address.
        "POST /webhooks/contact-center/{kind}/{org}/messages",
        # ADR 0131 point 7: the video platform calls it, verified by the connection's own secret.
        "POST /webhooks/webex/{org}",
        "GET /g/{slug}",
        "GET /g/{slug}/book",
        "GET /g/{slug}/booked",
        "GET /g/{slug}/closure",
        "GET /g/{slug}/closure/image",
        "GET /g/{slug}/direct",
        "POST /g/{slug}/book",
        "POST /g/{slug}/direct",
        "GET /o/{slug}/font/{role}",
        "GET /o/{slug}/instruction/{locale}/{kind}",
        "HEAD /o/{slug}/instruction/{locale}/{kind}",
        "GET /o/{slug}/logo",
        "GET /o/{slug}/theme.css",
    }
)
QUERY_SCOPED = frozenset(
    {
        "GET /admin/audit",
        "GET /admin/audit/export.csv",
        "GET /admin/staff",
        "GET /admin/staff/export.csv",
    }
)
"""Admin lists whose scope comes from the principal; ``group`` or ``organisation`` in the query
only narrows. ``test_privacy_sweep_exports`` proves a narrowing cannot widen."""


def refuses_the_other_organisation(by_path: dict[str, dict[str, int]]) -> bool:
    """Whether one case shows an administrator of the other organisation refused.

    A path under ``andere`` is tried by the organisation admin of ``demo``, any other path by
    the organisation admin of ``andere``; both must get 403 or 404.
    """
    for path, by_role in by_path.items():
        if "andere" in path:
            other = by_role["org_admin (demo)"]
        elif "demo" in path:
            other = by_role["org_admin (andere)"]
        else:
            continue
        if other in {403, 404}:
            return True
    return False


def test_every_route_with_an_organisation_or_group_is_in_the_matrix_sweep(site: Site) -> None:
    app = site.app
    scoped = scoped_routes(all_routes(app.routes))

    admin = {k for k in scoped if k.split(" ", 1)[1].startswith("/admin")}
    missing = sorted(admin - set(EXPECTED))
    assert missing == [], f"add these to the matrix sweep (EXPECTED): {missing}"
    unproved = sorted(
        k for k in admin - QUERY_SCOPED if not refuses_the_other_organisation(EXPECTED[k])
    )
    assert unproved == [], f"no case refuses the other organisation for: {unproved}"
    assert QUERY_SCOPED <= admin
    outside = set(scoped) - admin
    assert outside == PUBLIC_SCOPED, (
        f"a route addressing an organisation or group: {sorted(outside ^ PUBLIC_SCOPED)}; "
        "decide who may call it and add it to the sweep or to PUBLIC_SCOPED"
    )
