"""A configuration document cannot take the witnesses away in silence (ADR 0162), on SQLite."""

import json
from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.adapters.db.models import AlertTargetRow, AuditEventRow, LogDestinationRow, OrganisationRow
from app.adapters.db.uow import SqlUnitOfWork
from app.domain.alert_farewell import Farewell
from app.domain.alert_model import AlertTarget, RenderedAlert
from app.domain.alerts import Alert
from tests.fakes.clock import FixedClock
from tests.fakes.integrations import FakeAlertSenders
from tests.support.config_service import CLOCK, HOST, NOW, service

HEADER = {"format": "openplanner.config/v1"}
ADDRESS = "ops@voorbeeld.nl"


@pytest.fixture
async def installation(engine: AsyncEngine) -> AsyncEngine:
    """One running log destination, and one alert target of the platform and of ``acme``."""
    async with AsyncSession(engine) as session, session.begin():
        acme = OrganisationRow(name="Acme", slug="acme")
        session.add(acme)
        await session.flush()
        for owner in (None, acme.id):
            session.add(
                AlertTargetRow(
                    organisation_id=owner, kind="email", address=ADDRESS, min_level="warning"
                )
            )
        session.add(
            LogDestinationRow(
                name="siem",
                kind="http",
                address="https://siem.voorbeeld.nl:8088",
                min_level="info",
                categories="audit,system",
                include_trace=True,
                enabled=True,
                created_at=NOW,
                updated_at=NOW,
            )
        )
    return engine


def compose(alert: Alert, target: AlertTarget, reports: int, locale: str) -> RenderedAlert:
    return RenderedAlert(alert.action, alert.reason, "")


async def applied(
    engine: AsyncEngine, body: dict[str, Any]
) -> tuple[list[tuple[str, str | None]], list[tuple[str, str]]]:
    """Apply a document; return the signals (reason, organisation) and the last messages."""
    senders = FakeAlertSenders()
    farewell = Farewell(SqlUnitOfWork(engine), FixedClock(CLOCK), senders, compose)
    documents = service(engine, farewell=farewell)
    data = json.dumps({**HEADER, **body}).encode()
    plan = await documents.plan(HOST, data, None)
    assert plan.ok, plan.refusals
    await documents.apply(HOST, data, None, plan.digest)
    async with AsyncSession(engine) as session:
        rows = list(
            await session.scalars(
                select(AuditEventRow).where(AuditEventRow.action == "protection.weakened")
            )
        )
        assert len({row.detail for row in rows}) == len(rows)  # each one an alert of its own
        signals = [(row.reason, row.organisation) for row in rows]
    return signals, [(address, message.text) for address, message in senders.sent]


def destination(**fields: object) -> dict[str, Any]:
    return {"platform": {"log_destinations": [{"name": "siem", **fields}]}}


@pytest.mark.parametrize(
    "fields",
    [
        {"action": "delete"},
        {"enabled": False},
        {"min_level": "critical"},
        {"categories": "system"},
        {"address": "https://elsewhere.voorbeeld.nl:8088"},
        {"include_trace": False},
    ],
)
async def test_a_document_that_weakens_a_running_destination_raises_the_signal(
    installation: AsyncEngine, fields: dict[str, object]
) -> None:
    signals, _ = await applied(installation, destination(**fields))

    assert signals == [("log_destination_weakened", None)]


async def test_a_document_that_gives_a_destination_more_raises_none(
    installation: AsyncEngine,
) -> None:
    signals, _ = await applied(installation, destination(categories="audit,system,security"))

    assert signals == []


@pytest.mark.parametrize("owner", [None, "acme"])
async def test_a_target_that_a_document_removes_gets_a_last_message(
    installation: AsyncEngine, owner: str | None
) -> None:
    targets = {"alert_targets": {"email": {ADDRESS: None}}}
    body = {"organisations": [{"slug": owner, **targets}]} if owner else {"platform": targets}
    signals, told = await applied(installation, body)

    assert signals == [("alert_target_weakened", owner)]
    assert told == [(ADDRESS, "alert_target_weakened")]


async def test_a_target_limited_to_outages_raises_the_signal_and_stays(
    installation: AsyncEngine,
) -> None:
    async with AsyncSession(installation) as session, session.begin():
        await session.execute(update(AlertTargetRow).values(confirmed_at=NOW))
    body = {"platform": {"alert_targets": {"email": {ADDRESS: "outage"}}}}
    signals, told = await applied(installation, body)

    assert signals == [("alert_target_weakened", None)]
    assert told == []
    async with AsyncSession(installation) as session:  # the route is the same one
        assert set(await session.scalars(select(AlertTargetRow.confirmed_at))) == {NOW}


async def test_deleting_the_organisation_tells_the_platform_once(
    installation: AsyncEngine,
) -> None:
    body = {"organisations": [{"slug": "acme", "action": "delete"}]}
    signals, told = await applied(installation, body)

    assert signals == [("alert_target_weakened", None)]
    assert told == []


EMAIL = {
    "host": "mail.elsewhere.example",
    "port": 587,
    "security": "starttls",
    "sender_address": "plan@voorbeeld.nl",
}


async def test_a_mail_server_that_a_document_moves_is_told_by_the_old_route(
    installation: AsyncEngine,
) -> None:
    signals, told = await applied(
        installation, {"organisations": [{"slug": "acme", "email": EMAIL}]}
    )

    assert signals == [("alert_mail_changed", "acme")]
    assert told == [(ADDRESS, "alert_mail_changed")]


async def test_the_platforms_mail_server_carries_the_alerts_of_organisations_too(
    installation: AsyncEngine,
) -> None:
    async with AsyncSession(installation) as session, session.begin():
        await session.execute(update(AlertTargetRow).values(confirmed_at=NOW))
    body = {"platform": {"settings": {"smtp_host": "mail.elsewhere.example"}}}
    signals, told = await applied(installation, body)

    assert signals == [("alert_mail_changed", None)]
    assert told == [(ADDRESS, "alert_mail_changed")] * 2
    async with AsyncSession(installation) as session:  # confirmed by the route that is gone
        assert set(await session.scalars(select(AlertTargetRow.confirmed_at))) == {None}


async def test_two_losses_in_one_document_are_two_alerts_and_one_message(
    installation: AsyncEngine,
) -> None:
    body = {
        "platform": {
            "settings": {"smtp_host": "mail.elsewhere.example"},
            "alert_targets": {"email": {ADDRESS: None}},
            "log_destinations": [{"name": "siem", "enabled": False}],
        }
    }
    signals, told = await applied(installation, body)

    assert sorted(reason for reason, _ in signals) == [
        "alert_mail_changed",
        "alert_target_weakened",
        "log_destination_weakened",
    ]
    assert len(told) == 2  # the platform's address once, and the organisation's
