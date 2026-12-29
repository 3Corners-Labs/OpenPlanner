"""The operations client over HTTP: status, a new organisation, its administrator (ADR 0159)."""

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta

import pytest
import structlog
from pydantic import SecretStr

from app.adapters.db.engine import create_engine
from app.adapters.db.seed import seed_demo
from app.adapters.db.uow import SqlUnitOfWork
from app.config import Settings
from app.domain.api_access import ApiAccessService
from app.domain.api_clients import OPERATIONS_CLIENT_ID, IssuedSecret, new_secret
from app.domain.authorization import API_SCOPES, OPERATIONS_SCOPES, Scope
from app.domain.maintenance import MaintenanceReason, MaintenanceState
from app.domain.scheduling import RESERVED_SLUGS
from app.domain.staff import StaffMember
from app.domain.storage import GradedStorage, StorageGrade, StorageUsage
from app.domain.worker_check import WorkerHeartbeat
from app.main import create_app
from tests.fakes.clock import FixedClock
from tests.fakes.staff_directory import FakeStaffDirectory
from tests.support.agent_api import BASE, Agent, switched_on
from tests.support.app_client import served
from tests.support.domain import NOW

SECRET = new_secret()
PERSON = {"first_name": "Nina", "last_name": "Nieuw", "email": "nina@example.test"}
ACME = {"name": "Acme", "default_locale": "en"}


@pytest.fixture
def directory() -> FakeStaffDirectory:
    return FakeStaffDirectory()


@pytest.fixture
async def agent(
    settings: Settings, database_url: str, directory: FakeStaffDirectory
) -> AsyncIterator[Agent]:
    """The app as a host declares it: nobody switched anything on in the portal."""
    engine = create_engine(database_url)
    await seed_demo(engine)
    await engine.dispose()
    declared = switched_on(
        settings,
        database_url,
        operations_client_secret=SecretStr(SECRET),
        operations_client_networks="127.0.0.0/8",
        staff_directory_enabled=True,
    )
    app = create_app(declared, FixedClock(NOW), staff_directory=directory)
    async with served(app) as client:
        service: ApiAccessService = app.state.api_access
        yield Agent(client, app, service)


@pytest.fixture
async def headers(agent: Agent) -> dict[str, str]:
    async with SqlUnitOfWork(agent.app.state.engine).read() as tx:
        client = await tx.get_api_client(OPERATIONS_CLIENT_ID)
    assert client is not None
    return await agent.bearer(IssuedSecret(client, SECRET))


async def test_me_shows_a_client_without_an_organisation(
    agent: Agent, headers: dict[str, str]
) -> None:
    body = (await agent.client.get(f"{BASE}/me", headers=headers)).json()

    assert body["organisation"] is None
    assert set(body["scopes"]) == set(OPERATIONS_SCOPES)


async def test_the_status_names_what_needs_attention(agent: Agent, headers: dict[str, str]) -> None:
    response = await agent.client.get(f"{BASE}/installation", headers=headers)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["verdict"] == "attention"
    assert "worker_silent" in body["attention"]
    assert body["worker"] == {"alive": False, "seen_at": None, "version": None}
    assert body["certificate"] is None
    assert body["update_backups"] == {"count": 0, "oldest_at": None, "grade": "none"}


async def test_a_healthy_installation_answers_ok(
    agent: Agent, headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    roomy = GradedStorage(StorageUsage(80, 100, 10), StorageGrade.OK)
    monkeypatch.setattr("app.main.graded_storage", lambda settings: roomy)
    async with SqlUnitOfWork(agent.app.state.engine).locked() as tx:
        version = agent.app.state.settings.app_version
        await tx.save_worker_heartbeat(WorkerHeartbeat(NOW, version, ("create_video_room",)))

    body = (await agent.client.get(f"{BASE}/installation", headers=headers)).json()

    assert (body["verdict"], body["attention"]) == ("ok", [])
    assert body["worker"]["alive"] is True
    assert body["storage"] == {"grade": "ok", "free_percent": 80, "database_bytes": 10}


async def test_a_field_name_the_caller_made_up_is_not_logged(
    agent: Agent, headers: dict[str, str]
) -> None:
    url = f"{BASE}/organisations/acme/administrator"

    with structlog.testing.capture_logs() as logs:
        response = await agent.client.put(url, headers=headers, json={"nina@example.test": 1})

    assert response.status_code == 422
    [refused] = [e for e in logs if e["event"] == "agent_api.invalid_request"]
    assert "unknown field" in refused["fields"]
    assert "nina" not in repr(logs)


async def test_the_status_names_no_organisation_team_or_person(
    agent: Agent, headers: dict[str, str]
) -> None:
    text = (await agent.client.get(f"{BASE}/installation", headers=headers)).text.lower()

    assert "demo" not in text
    assert "@" not in text


async def test_a_new_organisation_and_its_administrator(
    agent: Agent, headers: dict[str, str], directory: FakeStaffDirectory
) -> None:
    url = f"{BASE}/organisations/acme"

    first = await agent.client.put(url, headers=headers, json=ACME)
    again = await agent.client.put(url, headers=headers, json=ACME)
    invited = await agent.client.put(f"{url}/administrator", headers=headers, json=PERSON)
    repeated = await agent.client.put(f"{url}/administrator", headers=headers, json=PERSON)
    read = await agent.client.get(url, headers=headers)

    assert (first.status_code, again.status_code) == (201, 200)
    assert first.json() == {"organisation": "acme", **ACME, "administrator": "none"}
    assert invited.status_code == 200, invited.text
    assert invited.json() == repeated.json() == {"organisation": "acme", "state": "invited"}
    assert len(directory.mails) == 1
    assert read.json()["administrator"] == "invited"
    [created] = directory.users.values()
    assert {v.split(":", 1)[1] for v in created.entitlements} == {"org_admin:acme"}


async def test_an_existing_organisation_is_never_changed(
    agent: Agent, headers: dict[str, str]
) -> None:
    url = f"{BASE}/organisations/acme"
    await agent.client.put(url, headers=headers, json=ACME)

    response = await agent.client.put(url, headers=headers, json={**ACME, "name": "Other"})

    assert (response.status_code, response.json()["error"]) == (409, "slug_taken")
    assert (await agent.client.get(url, headers=headers)).json()["name"] == "Acme"
    async with SqlUnitOfWork(agent.app.state.engine).read() as tx:
        events = await tx.list_audit_events(Scope(everything=True))
    assert any(e.event.reason == "slug_taken" for e in events)


async def test_a_working_organisation_gets_no_administrator_from_outside(
    agent: Agent, headers: dict[str, str], directory: FakeStaffDirectory
) -> None:
    response = await agent.client.put(
        f"{BASE}/organisations/demo/administrator", headers=headers, json=PERSON
    )

    assert (response.status_code, response.json()["error"]) == (409, "organisation_in_use")
    assert directory.users == {}


async def test_a_failed_mail_is_repeated_with_resend(
    agent: Agent, headers: dict[str, str], directory: FakeStaffDirectory
) -> None:
    url = f"{BASE}/organisations/acme"
    await agent.client.put(url, headers=headers, json=ACME)
    directory.mail_fails = True
    failed = await agent.client.put(f"{url}/administrator", headers=headers, json=PERSON)
    directory.mail_fails = False

    sent = await agent.client.put(
        f"{url}/administrator", headers=headers, json={**PERSON, "resend": True}
    )

    assert (failed.status_code, failed.json()["error"]) == (502, "staff_mail_failed")
    assert sent.json()["state"] == "invited"
    assert len(directory.mails) == 1


async def test_no_answer_or_audit_event_repeats_the_person(
    agent: Agent, headers: dict[str, str]
) -> None:
    url = f"{BASE}/organisations/acme"
    await agent.client.put(url, headers=headers, json=ACME)
    good = await agent.client.put(f"{url}/administrator", headers=headers, json=PERSON)
    bad = await agent.client.put(
        f"{url}/administrator", headers=headers, json={**PERSON, "email": "no-address", "x": 1}
    )

    assert bad.status_code == 422
    assert "nina" not in (good.text + bad.text).lower()
    assert "no-address" not in bad.text


@pytest.mark.parametrize("slug", [sorted(RESERVED_SLUGS)[0], "Bad_Slug"])
async def test_a_reserved_or_invalid_slug_is_refused(
    agent: Agent, headers: dict[str, str], slug: str
) -> None:
    response = await agent.client.put(f"{BASE}/organisations/{slug}", headers=headers, json=ACME)

    assert response.status_code in (409, 422)


async def test_an_unknown_organisation_is_not_found(agent: Agent, headers: dict[str, str]) -> None:
    for call in (
        agent.client.get(f"{BASE}/organisations/nowhere", headers=headers),
        agent.client.put(
            f"{BASE}/organisations/nowhere/administrator", headers=headers, json=PERSON
        ),
    ):
        response = await call
        assert (response.status_code, response.json()["error"]) == (404, "organisation_not_found")


async def test_during_maintenance_it_reads_but_does_not_write(
    agent: Agent, headers: dict[str, str]
) -> None:
    async with SqlUnitOfWork(agent.app.state.engine).locked() as tx:
        await tx.save_maintenance_state(
            MaintenanceState(True, NOW, "host-cli", None, MaintenanceReason.UPDATE)
        )
    agent.app.state.clock.advance(timedelta(minutes=1))

    status = await agent.client.get(f"{BASE}/installation", headers=headers)
    write = await agent.client.put(f"{BASE}/organisations/acme", headers=headers, json=ACME)

    assert status.json()["maintenance"] is True
    assert "maintenance" in status.json()["attention"]
    assert (write.status_code, write.json()["error"]) == (503, "maintenance")


async def test_it_reaches_no_team_and_no_route_of_another_scope(
    agent: Agent, headers: dict[str, str]
) -> None:
    # A team a client may not reach is answered like one that does not exist.
    for path, status in (
        ("groups/demo/availability?from=2026-01-01&to=2026-01-02", 404),
        ("groups/demo/readiness", 404),
        ("groups", 403),
        ("configuration", 403),
        ("reports/usage?from=2025-12-01&to=2025-12-02", 403),
    ):
        response = await agent.client.get(f"{BASE}/{path}", headers=headers)
        assert response.status_code == status, path


async def test_an_ordinary_client_reaches_none_of_these_routes(agent: Agent) -> None:
    others = sorted(str(s) for s in API_SCOPES if s not in OPERATIONS_SCOPES)
    bearer = await agent.bearer(await agent.register(scopes=others))

    for method, path in (
        ("GET", "installation"),
        ("GET", "organisations/demo"),
        ("PUT", "organisations/acme"),
        ("PUT", "organisations/demo/administrator"),
    ):
        response = await agent.client.request(
            method, f"{BASE}/{path}", headers=bearer, json=ACME if method == "PUT" else None
        )
        assert response.status_code == 403, path


async def test_an_active_administrator_is_told_apart(
    agent: Agent, headers: dict[str, str], directory: FakeStaffDirectory
) -> None:
    url = f"{BASE}/organisations/acme"
    await agent.client.put(url, headers=headers, json=ACME)
    await agent.client.put(f"{url}/administrator", headers=headers, json=PERSON)
    [user] = directory.users.values()
    async with SqlUnitOfWork(agent.app.state.engine).locked() as tx:
        await tx.save_staff(StaffMember(user.id, "Nina", frozenset(), frozenset(), NOW, NOW, NOW))

    assert (await agent.client.get(url, headers=headers)).json()["administrator"] == "active"
    directory.users[user.id] = replace(directory.users[user.id], enabled=False)
    assert (await agent.client.get(url, headers=headers)).json()["administrator"] == "disabled"
