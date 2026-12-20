"""The organisations' own Webex connections, sealed in one record each (ADR 0131 points 1, 3)."""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta

from app.adapters.db.record_names import organisation_reports
from app.adapters.webex_connections import SealedWebexConnections, api_base_of
from app.domain.webex_connection import MovePlan, WebexConnectionChange
from tests.fakes.integrations import FakeReports, FakeSecrets
from tests.support.domain import NOW

CHANGE = WebexConnectionChange("client", client_secret="client-secret", refresh_token="refresh")
CONTACT_CENTER = {
    "kind": "webex_cc",
    "api_base_url": "https://api.wxcc-eu1.cisco.com",
    "client_id": "cc-client",
    "client_secret": "cc-secret",
    "refresh_token": "cc-refresh",
    "webhook_secret": "w" * 43,
}


async def test_one_record_holds_the_connection_and_the_view_shows_no_secret() -> None:
    secrets = FakeSecrets()
    connections = SealedWebexConnections(secrets, FakeReports())

    await connections.save(1, CHANGE, NOW)

    record = dict(secrets.values["webex:1"])
    made = record.pop("webhook_secret")
    assert isinstance(made, str)
    assert len(made) >= 43
    assert record == {
        "client_id": "client",
        "client_secret": "client-secret",
        "refresh_token": "refresh",
        "webhook_secret_at": NOW.isoformat(),
    }
    shown = await connections.get(1)
    assert shown is not None
    assert shown.complete
    assert shown.api_base_url is None
    assert shown.webhook_secret_at == NOW
    assert not shown.has_previous_webhook_secret
    assert "client-secret" not in repr(shown)
    assert "client-secret" not in repr(await connections.credentials(1))
    assert made not in repr(shown) + repr(await connections.credentials(1))


async def test_a_blank_secret_keeps_the_stored_one_and_the_tokens_stay() -> None:
    secrets = FakeSecrets()
    connections = SealedWebexConnections(secrets, FakeReports())
    await connections.save(1, CHANGE, NOW)
    secrets.values["webex-tokens:1"] = {"access_token": "a"}

    await connections.save(1, WebexConnectionChange("client"), NOW)

    assert secrets.values["webex:1"]["client_secret"] == "client-secret"
    assert "webex-tokens:1" in secrets.values


async def test_another_client_or_host_drops_the_tokens_the_previous_one_was_given() -> None:
    secrets = FakeSecrets()
    connections = SealedWebexConnections(secrets, FakeReports())
    await connections.save(1, CHANGE, NOW)
    secrets.values["webex-tokens:1"] = {"access_token": "a"}

    await connections.save(1, WebexConnectionChange("client", "https://webex.voorbeeld.nl"), NOW)

    assert "webex-tokens:1" not in secrets.values
    credentials = await connections.credentials(1)
    assert credentials is not None
    assert credentials.api_base_url == "https://webex.voorbeeld.nl"
    assert api_base_of(credentials.api_base_url) == "https://webex.voorbeeld.nl/v1"


async def test_deleting_removes_the_connection_and_its_tokens() -> None:
    secrets = FakeSecrets()
    connections = SealedWebexConnections(secrets, FakeReports())
    await connections.save(1, CHANGE, NOW)
    secrets.values["webex-tokens:1"] = {"access_token": "a"}

    await connections.delete(1)

    assert secrets.values == {}


async def test_deleting_also_removes_the_stored_checks_so_a_reused_id_shows_none() -> None:
    """The registration check holds host accounts and webhook ids: they go with the connection."""
    reports = FakeReports()
    connections = SealedWebexConnections(FakeSecrets(), reports)
    await connections.save(1, CHANGE, NOW)

    await connections.delete(1)

    assert {"webhook_registrations:1", "webhook_health:1"} <= set(reports.deleted)
    assert set(organisation_reports(1)) <= set(reports.deleted)


async def test_a_webex_cc_record_is_adopted_once_with_its_tokens_and_keeps_its_copy() -> None:
    secrets = FakeSecrets()
    secrets.values["contact-center:1"] = dict(CONTACT_CENTER)
    secrets.values["contact-center-tokens:1"] = {"access_token": "a", "bootstrap": "f"}
    connections = SealedWebexConnections(secrets, FakeReports())

    assert await connections.move_plan(1) is MovePlan.MAKE
    await connections.move(1, MovePlan.MAKE, NOW)
    assert await connections.move_plan(1) is MovePlan.NOTHING

    assert secrets.values["webex:1"] == {
        "client_id": "cc-client",
        "client_secret": "cc-secret",
        "refresh_token": "cc-refresh",
    }
    assert secrets.values["webex-tokens:1"] == {"access_token": "a", "bootstrap": "f"}
    # minor N keeps the copy, marked as moved
    assert secrets.values["contact-center:1"] == {**CONTACT_CENTER, "moved_to_webex": True}


async def test_nothing_is_adopted_over_a_connection_or_from_another_record() -> None:
    secrets = FakeSecrets()
    secrets.values["contact-center:1"] = dict(CONTACT_CENTER)
    secrets.values["contact-center:2"] = {**CONTACT_CENTER, "kind": "other"}
    connections = SealedWebexConnections(secrets, FakeReports())
    await connections.save(1, CHANGE, NOW)

    plans = [await connections.move_plan(org) for org in (1, 2, 3)]
    assert plans == [MovePlan.MARK, MovePlan.NOTHING, MovePlan.NOTHING]
    for org, plan in zip((1, 2, 3), plans, strict=True):
        await connections.move(org, plan, NOW)

    assert secrets.values["webex:1"]["client_id"] == "client"
    assert secrets.values["contact-center:1"]["moved_to_webex"] is True  # only marked
    assert "webex:2" not in secrets.values


async def test_a_removed_connection_is_not_made_again_by_the_next_start() -> None:
    secrets = FakeSecrets()
    secrets.values["contact-center:1"] = dict(CONTACT_CENTER)
    connections = SealedWebexConnections(secrets, FakeReports())
    await connections.move(1, await connections.move_plan(1), NOW)

    await connections.delete(1)

    assert await connections.move_plan(1) is MovePlan.NOTHING
    assert "webex:1" not in secrets.values


async def test_the_last_check_goes_with_the_service_app_it_was_about() -> None:
    secrets, reports = FakeSecrets(), FakeReports()
    connections = SealedWebexConnections(secrets, reports)
    await connections.save(1, CHANGE, NOW)
    await connections.save(1, WebexConnectionChange("client"), NOW)
    assert reports.deleted == []  # the same Service App keeps its check

    await connections.save(1, WebexConnectionChange("other-client", None, "s", "r"), NOW)
    await connections.delete(1)

    assert reports.deleted.count("service_app_check:1") == 2
    assert set(reports.deleted) == set(organisation_reports(1))


async def test_a_connection_saved_during_the_move_never_gets_the_contact_centers_tokens() -> None:
    """The plan said MAKE, but the portal saved another Service App before the copy."""
    secrets = FakeSecrets()
    secrets.values["contact-center:1"] = dict(CONTACT_CENTER)
    secrets.values["contact-center-tokens:1"] = {"access_token": "cc-access"}
    connections = SealedWebexConnections(secrets, FakeReports())
    plan = await connections.move_plan(1)

    await connections.save(1, CHANGE, NOW)
    await connections.move(1, plan, NOW)

    assert secrets.values["webex:1"]["client_id"] == "client"
    assert "webex-tokens:1" not in secrets.values
    assert secrets.values["contact-center:1"]["moved_to_webex"] is True


class _Interleaved(FakeSecrets):
    """A store that runs ``step`` once, just before the update of the record ``name``."""

    def __init__(self, name: str) -> None:
        super().__init__()
        self.name = name
        self.step: Callable[[], Awaitable[None]] | None = None

    async def update(
        self,
        name: str,
        change: Callable[[dict[str, object] | None], dict[str, object] | None],
        now: datetime,
    ) -> bool:
        if name == self.name and self.step is not None:
            step, self.step = self.step, None
            await step()
        return await super().update(name, change, now)


async def test_a_save_between_the_moves_read_and_its_copy_leaves_no_tokens() -> None:
    """The move read the same Service App; another host was saved before its tokens landed."""
    secrets = _Interleaved("webex-tokens:1")
    secrets.values["contact-center:1"] = dict(CONTACT_CENTER)
    secrets.values["contact-center-tokens:1"] = {"access_token": "cc-access"}
    secrets.values["webex:1"] = {"client_id": "cc-client", "client_secret": "cc-secret"}
    connections = SealedWebexConnections(secrets, FakeReports())
    elsewhere = WebexConnectionChange("cc-client", api_base_url="https://webex.voorbeeld.nl")
    plan = await connections.move_plan(1)

    async def save() -> None:
        await connections.save(1, elsewhere, NOW)

    secrets.step = save
    await connections.move(1, plan, NOW)

    assert secrets.values["webex:1"]["api_base_url"] == "https://webex.voorbeeld.nl"
    assert "webex-tokens:1" not in secrets.values


async def test_tokens_copied_while_a_save_writes_are_deleted_by_that_save() -> None:
    """The other order: the move's copy lands between the save's first delete and its write."""
    secrets = _Interleaved("webex:1")
    secrets.values["webex:1"] = {"client_id": "cc-client", "client_secret": "cc-secret"}
    connections = SealedWebexConnections(secrets, FakeReports())
    elsewhere = WebexConnectionChange("cc-client", api_base_url="https://webex.voorbeeld.nl")

    async def copy() -> None:
        secrets.values["webex-tokens:1"] = {"access_token": "cc-access"}

    secrets.step = copy
    await connections.save(1, elsewhere, NOW)

    assert "webex-tokens:1" not in secrets.values


async def test_a_move_stopped_after_the_record_brings_the_tokens_at_the_next_start() -> None:
    secrets = FakeSecrets()
    secrets.values["contact-center:1"] = dict(CONTACT_CENTER)
    secrets.values["contact-center-tokens:1"] = {"access_token": "cc-access"}
    secrets.values["webex:1"] = {
        "client_id": "cc-client",
        "client_secret": "cc-secret",
        "refresh_token": "cc-refresh",
    }
    connections = SealedWebexConnections(secrets, FakeReports())

    plan = await connections.move_plan(1)
    await connections.move(1, plan, NOW)

    assert plan is MovePlan.MARK
    assert secrets.values["webex-tokens:1"] == {"access_token": "cc-access"}


async def test_a_move_that_stopped_half_way_is_finished_and_never_overwrites() -> None:
    """Record, tokens, mark: the next start completes what is missing, never overwriting."""
    secrets = FakeSecrets()
    secrets.values["contact-center:1"] = dict(CONTACT_CENTER)
    secrets.values["contact-center-tokens:1"] = {"access_token": "a"}
    secrets.values["webex-tokens:1"] = {"access_token": "already-there"}
    connections = SealedWebexConnections(secrets, FakeReports())

    await connections.move(1, await connections.move_plan(1), NOW)

    assert secrets.values["webex-tokens:1"] == {"access_token": "already-there"}
    assert secrets.values["webex:1"]["client_id"] == "cc-client"
    assert secrets.values["contact-center:1"]["moved_to_webex"] is True


async def test_a_new_connection_has_its_webhook_secret_and_a_save_keeps_it() -> None:
    connections = SealedWebexConnections(FakeSecrets(), FakeReports())
    await connections.save(1, CHANGE, NOW)
    first = await connections.webhook_secrets(1)

    await connections.save(1, WebexConnectionChange("client", "https://webex.example.com"), NOW)
    moved = await connections.webhook_secrets(1)
    await connections.save(1, WebexConnectionChange("client", "https://webex.example.com"), NOW)

    assert first is not None
    assert first.previous is None
    assert first.rotated_at == NOW
    # A save of the same Service App keeps the secret; another host is another Webex organisation:
    # a new secret, and no overlap, because a move is not a rotation (ADR 0131 point 7).
    assert moved is not None
    assert moved.current != first.current
    assert moved.previous is None
    assert await connections.webhook_secrets(1) == moved


async def test_a_rotation_keeps_the_secret_before_it_for_the_overlap_only() -> None:
    secrets = FakeSecrets()
    connections = SealedWebexConnections(secrets, FakeReports())
    await connections.save(1, CHANGE, NOW)
    first = await connections.webhook_secrets(1)
    later = NOW + timedelta(minutes=10)

    await connections.rotate_webhook_secret(1, later)
    rotated = await connections.webhook_secrets(1)
    shown = await connections.get(1)

    assert first is not None
    assert rotated is not None
    assert rotated.current != first.current
    assert rotated.previous == first.current
    assert rotated.rotated_at == later
    assert shown is not None
    assert shown.has_previous_webhook_secret
    overlap = timedelta(minutes=60)
    assert await connections.drop_expired_previous([1], later + timedelta(minutes=30), overlap) == 0
    assert await connections.drop_expired_previous([1], later + timedelta(minutes=61), overlap) == 1
    ended = await connections.webhook_secrets(1)
    assert ended is not None
    assert ended.previous is None
    assert ended.current == rotated.current


async def test_a_connection_without_a_secret_gets_one_once_and_nothing_without_a_connection() -> (
    None
):
    secrets = FakeSecrets()
    connections = SealedWebexConnections(secrets, FakeReports())
    await connections.ensure_webhook_secret(1, NOW)
    assert await connections.webhook_secrets(1) is None
    secrets.values["webex:1"] = {"client_id": "client", "client_secret": "s", "refresh_token": "r"}

    await connections.ensure_webhook_secret(1, NOW)
    made = await connections.webhook_secrets(1)
    await connections.ensure_webhook_secret(1, NOW + timedelta(minutes=1))

    assert made is not None
    assert await connections.webhook_secrets(1) == made
    await connections.rotate_webhook_secret(2, NOW)
    assert await connections.webhook_secrets(2) is None
