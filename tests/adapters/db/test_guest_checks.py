"""Which Service App check counts for an organisation's guests (ADR 0123 point 17, ADR 0131 4).

``app.adapters.guest_checks`` reads the stored checks through ``ReportStore``, so it is tested
here, on a migrated database, next to the store.
"""

from sqlalchemy.ext.asyncio import AsyncEngine

from app.adapters.db.reports import ReportStore
from app.adapters.diagnostics import CheckResult
from app.adapters.guest_checks import GuestChecks
from app.adapters.service_app_check import store_service_app_check
from app.adapters.webex_connections import SealedWebexConnections
from app.domain.guest_access import GUEST_PROBE, GuestCheck
from app.domain.integration_check import SERVICE_APP_REPORT, organisation_service_app_report
from app.domain.webex_connection import WebexConnectionChange
from tests.fakes.integrations import FakeReports, FakeSecrets
from tests.support.domain import NOW

MEETINGS = CheckResult("GET /meetings", 200, True, "ok")
GUEST_OK = CheckResult(GUEST_PROBE, 200, True, "ok")
GUEST_REFUSED = CheckResult(GUEST_PROBE, 403, False, "scope")
COMPLETE = WebexConnectionChange("client", client_secret="secret", refresh_token="refresh")


async def _own(secrets: FakeSecrets, change: WebexConnectionChange = COMPLETE) -> None:
    """Store organisation 1's own Webex connection."""
    await SealedWebexConnections(secrets, FakeReports()).save(1, change, NOW)


async def test_the_guest_fact_is_written_by_the_check_and_a_later_check_takes_it_away(
    engine: AsyncEngine,
) -> None:
    store = ReportStore(engine)
    checks = GuestChecks(None, store)
    installation = GuestCheck(own=False, passed=True)

    assert await checks.of(1) == GuestCheck(own=False, passed=False)  # no check has run
    await store_service_app_check(store, [MEETINGS, GUEST_OK], False, NOW)
    assert await checks.of(1) == installation
    await store_service_app_check(store, [MEETINGS, GUEST_REFUSED], False, NOW)
    assert not (await checks.of(1)).passed  # a revoked scope stops new choices of embedded
    await store_service_app_check(store, [MEETINGS, GUEST_OK], False, NOW)
    assert await checks.of(1) == installation
    await store_service_app_check(store, [MEETINGS], False, NOW)  # run with the switch off
    assert not (await checks.of(1)).passed


async def test_a_report_without_the_fact_does_not_count(engine: AsyncEngine) -> None:
    store = ReportStore(engine)

    await store.put(SERVICE_APP_REPORT, {"results": [{"name": GUEST_PROBE, "ok": True}]}, NOW)

    assert not (await GuestChecks(None, store).of(1)).passed  # a line is no fact


async def test_an_organisation_on_its_own_connection_counts_its_own_check_only(
    engine: AsyncEngine,
) -> None:
    """Seen on the test host: the own check minted a guest, the platform's did not (and back)."""
    store, secrets = ReportStore(engine), FakeSecrets()
    await _own(secrets)
    checks = GuestChecks(SealedWebexConnections(secrets, FakeReports()), store)
    own = organisation_service_app_report(1)

    await store_service_app_check(store, [MEETINGS, GUEST_OK], False, NOW, name=own)
    assert await checks.of(1) == GuestCheck(own=True, passed=True)
    assert await checks.of(2) == GuestCheck(own=False, passed=False)  # no connection of its own

    await store_service_app_check(store, [MEETINGS, GUEST_REFUSED], False, NOW, name=own)
    await store_service_app_check(store, [MEETINGS, GUEST_OK], False, NOW)
    assert await checks.of(1) == GuestCheck(own=True, passed=False)  # the platform's does not count
    assert await checks.of(2) == GuestCheck(own=False, passed=True)


async def test_an_incomplete_connection_leaves_the_installations_check_counting(
    engine: AsyncEngine,
) -> None:
    """Its meetings still go through the installation's Service App (ADR 0131 point 4)."""
    store, secrets = ReportStore(engine), FakeSecrets()
    await _own(secrets, WebexConnectionChange("client", client_secret="secret"))
    await store_service_app_check(store, [MEETINGS, GUEST_OK], False, NOW)

    checks = GuestChecks(SealedWebexConnections(secrets, FakeReports()), store)

    assert await checks.of(1) == GuestCheck(own=False, passed=True)
