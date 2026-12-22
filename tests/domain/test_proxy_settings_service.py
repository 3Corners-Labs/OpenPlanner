"""The proxy's settings handed to the proxy, its report read back (ADR 0129 step 2)."""

from collections.abc import Mapping
from dataclasses import dataclass

import pytest

from app.domain.admin import AdminService
from app.domain.audit import Outcome
from app.domain.errors import DomainError, ErrorCode
from app.domain.platform_settings import Source
from app.domain.proxy_settings import NETWORKS_KEY, document_serial, render_document
from app.domain.proxy_settings_service import ProxySettingsService, chosen_values
from app.domain.settings_registry import BY_KEY, SettingSpec
from app.domain.settings_service import SettingsService
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.fakes.proxy_volume import FakeProxyVolume, report_text
from tests.support.domain import DEMO_ORG_ADMIN, DEMO_SUPERUSER, NOW


class Harness:
    """The service with its volume, the stored settings and the audit log to inspect."""

    def __init__(self, *, bundled: bool = True, report: str | None = None) -> None:
        self.uow = InMemoryUnitOfWork()
        self.volume = FakeProxyVolume(report)
        self.bundled = bundled
        self.values: dict[str, object] = {}
        clock = FixedClock(NOW)
        admin = AdminService(self.uow, clock)

        def combination(_: Mapping[str, object]) -> str | None:
            return None

        settings = SettingsService(
            self.uow, clock, admin, locked=lambda: frozenset(), combination=combination
        )
        self.service = ProxySettingsService(
            admin,
            settings,
            self.volume,
            bundled=lambda: self.bundled,
            values=lambda: self.values,
        )

    def refusals(self) -> list[str]:
        return [e.reason for e in self.uow.state.audit if e.outcome is Outcome.FAILURE]


def test_sync_writes_the_document_for_the_chosen_values() -> None:
    harness = Harness()
    harness.values = {"proxy_read_header_timeout_seconds": 5}

    harness.service.sync()

    assert harness.volume.document == render_document({"proxy_read_header_timeout_seconds": 5})


def test_without_the_bundled_proxy_nothing_is_written_and_nothing_applies() -> None:
    harness = Harness(bundled=False, report=report_text())

    harness.service.sync()

    assert harness.volume.writes == 0
    assert not harness.service.state().applicable
    assert harness.service.state().report is None


def test_the_state_says_whether_the_proxy_saw_the_current_document() -> None:
    current = document_serial(render_document({}))
    seen = Harness(report=report_text(seen=current, applied=current))
    behind = Harness(report=report_text(seen="ab" * 32))

    assert not seen.service.state().pending
    assert behind.service.state().pending
    assert not Harness().service.state().pending  # no report: nothing to be behind on


async def test_keeping_networks_stores_the_others_as_untrusted() -> None:
    harness = Harness(report=report_text())

    await harness.service.keep_networks(DEMO_SUPERUSER, {"10.20.30.0/28"})

    assert harness.uow.state.platform_settings == {NETWORKS_KEY: "192.0.2.10"}


async def test_only_the_superuser_chooses_the_networks() -> None:
    harness = Harness(report=report_text())

    with pytest.raises(DomainError) as refused:
        await harness.service.keep_networks(DEMO_ORG_ADMIN, set())

    assert refused.value.code is ErrorCode.NOT_PERMITTED
    assert harness.uow.state.platform_settings == {}


@pytest.mark.parametrize(
    ("bundled", "report", "code"),
    [
        (False, report_text(), ErrorCode.TLS_SOURCE_NOT_APPLICABLE),
        (True, None, ErrorCode.PROXY_NOT_REPORTING),
        (True, report_text(locked="networks"), ErrorCode.SETTING_LOCKED),
    ],
    ids=["no bundled proxy", "no report", "locked by the host"],
)
async def test_the_networks_are_refused_and_audited_when_the_portal_cannot_know_them(
    bundled: bool, report: str | None, code: ErrorCode
) -> None:
    harness = Harness(bundled=bundled, report=report)

    with pytest.raises(DomainError) as refused:
        await harness.service.keep_networks(DEMO_SUPERUSER, set())

    assert refused.value.code is code
    assert refused.value.field == NETWORKS_KEY
    assert harness.refusals() == [code.value]
    assert harness.uow.state.platform_settings == {}


@dataclass(frozen=True)
class State:
    """A setting's state as the live settings give it."""

    spec: SettingSpec
    value: object
    source: Source


def test_a_code_default_is_no_choice_so_the_host_decides() -> None:
    states = [
        State(BY_KEY["proxy_read_header_timeout_seconds"], 10, Source.DEFAULT),
        State(BY_KEY["proxy_write_timeout_seconds"], 20, Source.PORTAL),
        State(BY_KEY["proxy_idle_timeout_seconds"], 30, Source.ENV),
        State(BY_KEY["log_level"], "DEBUG", Source.PORTAL),
    ]

    assert chosen_values(states) == {
        "proxy_write_timeout_seconds": 20,
        "proxy_idle_timeout_seconds": 30,
    }
