"""An organisation's own webhook address: found or not, and its pause (ADR 0124, 0131)."""

from dataclasses import dataclass, field
from datetime import datetime

import pytest

from app.domain.errors import DomainError, ErrorCode
from app.domain.networks import NetworkList
from app.domain.webhook_address import AddressState, WebhookTarget, find_target, set_pause
from app.domain.webhook_secrets import WebhookSecrets
from tests.support.domain import NOW

SECRETS = WebhookSecrets("current", None, NOW)


async def _organisation_id(slug: str) -> int | None:
    return 7 if slug == "demo" else None


async def _secrets(organisation_id: int) -> WebhookSecrets | None:
    return SECRETS


async def _no_secrets(organisation_id: int) -> WebhookSecrets | None:
    return None


async def _paused(organisation_id: int) -> AddressState:
    return AddressState(NetworkList(), inbound_enabled=False)


@pytest.mark.parametrize("slug", ["nobody", "../demo", ""])
async def test_a_slug_that_is_not_an_organisation_finds_nothing_and_names_nothing(
    slug: str,
) -> None:
    target = await find_target(slug, _organisation_id, _secrets, _paused)

    assert target == WebhookTarget()
    assert not target.found


async def test_an_organisation_without_a_secret_is_named_but_has_no_address() -> None:
    target = await find_target("demo", _organisation_id, _no_secrets, _paused)

    assert (target.found, target.organisation, target.secret) == (False, "demo", None)


async def test_the_address_carries_its_secrets_and_the_connections_state() -> None:
    target = await find_target("demo", _organisation_id, _secrets, _paused)

    assert target.found
    assert (target.organisation_id, target.secret, target.inbound_enabled) == (7, "current", False)


@dataclass
class Connections:
    """A store with one connection, or none."""

    inbound_enabled: bool | None
    changes: list[bool] = field(default_factory=list)

    async def get(self, organisation_id: int) -> AddressState | None:
        if self.inbound_enabled is None:
            return None
        return AddressState(inbound_enabled=self.inbound_enabled)

    async def set_inbound_enabled(self, organisation_id: int, enabled: bool, now: datetime) -> None:
        self.changes.append(enabled)
        self.inbound_enabled = enabled


async def test_the_pause_is_a_state_never_a_toggle_and_only_a_change_is_audited() -> None:
    connections = Connections(inbound_enabled=True)
    audited: list[str] = []

    async def audit(action: str) -> None:
        audited.append(action)

    first = await set_pause(
        connections, 7, enabled=False, now=NOW, audit=audit, missing="connection"
    )
    again = await set_pause(
        connections, 7, enabled=False, now=NOW, audit=audit, missing="connection"
    )
    back = await set_pause(connections, 7, enabled=True, now=NOW, audit=audit, missing="connection")

    assert (first, again, back) == (True, False, True)
    assert audited == ["pause", "resume"]
    assert connections.changes == [False, True]


async def test_without_a_connection_the_pause_is_refused_by_its_field() -> None:
    async def audit(action: str) -> None:
        raise AssertionError(action)

    with pytest.raises(DomainError) as refused:
        await set_pause(
            Connections(inbound_enabled=None),
            7,
            enabled=False,
            now=NOW,
            audit=audit,
            missing="webex.connection",
        )

    assert (refused.value.code, refused.value.field) == (
        ErrorCode.INVALID_CONFIGURATION,
        "webex.connection",
    )
