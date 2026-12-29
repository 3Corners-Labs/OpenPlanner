"""Live settings: portal values applied on top of the environment, reloaded on change (§6)."""

import asyncio
from datetime import timedelta

from app.adapters.live_settings import LiveSettings, keep_current
from app.config import Settings
from app.domain.platform_settings import PlatformSettingsStore
from app.domain.scheduling import Organisation
from app.jobs.worker import staff_absence_allowed
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork


def _live(uow: InMemoryUnitOfWork, applied: list[Settings]) -> LiveSettings:
    store = PlatformSettingsStore(uow)
    return LiveSettings(Settings(environment="dev"), {}, store, FixedClock(), applied.append)


async def test_a_change_is_applied_and_handed_to_the_callback() -> None:
    uow, applied = InMemoryUnitOfWork(), []
    live = _live(uow, applied)
    await live.refresh()
    uow.state.settings_version = 1
    uow.state.platform_settings = {"admin_session_hours": 3}

    changed = await live.refresh()

    assert changed
    assert live.settings.admin_session_hours == 3
    assert applied[-1] is live.settings


async def test_without_a_change_the_callback_is_not_called_again() -> None:
    uow, applied = InMemoryUnitOfWork(), []
    live = _live(uow, applied)
    await live.refresh()
    calls = len(applied)

    assert not await live.refresh()
    assert len(applied) == calls


async def test_the_states_show_where_each_value_comes_from() -> None:
    uow = InMemoryUnitOfWork()
    uow.state.settings_version = 1
    uow.state.platform_settings = {"admin_session_hours": 3}
    live = _live(uow, [])
    await live.refresh()

    state = next(s for s in live.states() if s.spec.key == "admin_session_hours")

    assert (state.source, state.shown) == ("portal", "3")


async def test_a_failed_read_keeps_the_last_values() -> None:
    class Broken(InMemoryUnitOfWork):
        def read(self):  # type: ignore[no-untyped-def, override]
            raise RuntimeError("no such table")

    applied: list[Settings] = []
    live = _live(Broken(), applied)

    assert not await live.refresh()
    assert live.settings.admin_session_hours == 8
    assert applied == []


async def test_keep_current_refreshes_until_cancelled() -> None:
    uow, applied = InMemoryUnitOfWork(), []
    live = _live(uow, applied)
    await live.refresh()
    uow.state.settings_version = 1
    uow.state.platform_settings = {"admin_session_hours": 2}

    task = asyncio.create_task(keep_current(live, interval=0.001))
    for _ in range(100):
        await asyncio.sleep(0.001)
        if live.settings.admin_session_hours == 2:
            break
    task.cancel()

    assert live.settings.admin_session_hours == 2


async def test_values_that_break_a_rule_together_are_refused_together() -> None:
    uow = InMemoryUnitOfWork()
    uow.state.settings_version = 1
    # Each within its bounds, but critical is not below low (base: low 15, critical 5).
    uow.state.platform_settings = {"storage_critical_free_percent": 20.0}
    live = _live(uow, [])

    await live.refresh()

    assert live.refused
    assert live.settings.storage_critical_free_percent == 5.0


async def test_a_log_level_falls_back_once_its_expiry_passes() -> None:
    uow, clock, applied = InMemoryUnitOfWork(), FixedClock(), []
    uow.state.settings_version = 1
    uow.state.platform_settings = {"log_level": "DEBUG"}
    uow.state.platform_expiries = {"log_level": clock.now() + timedelta(hours=1)}
    live = LiveSettings(
        Settings(environment="dev"), {}, PlatformSettingsStore(uow), clock, applied.append
    )
    await live.refresh()
    assert live.settings.log_level == "DEBUG"

    clock.advance(timedelta(hours=1))

    assert await live.refresh()  # no new version, but the value lapsed
    assert live.settings.log_level == "INFO"
    assert applied[-1].log_level == "INFO"


async def test_locked_keys_and_combinations_follow_the_environment() -> None:
    live = LiveSettings(
        Settings(environment="dev"),
        {"ADMIN_SESSION_HOURS": "6"},
        PlatformSettingsStore(InMemoryUnitOfWork()),
        FixedClock(),
    )

    assert "admin_session_hours" in live.locked()
    assert live.combination_problem({"storage_critical_free_percent": 20.0}) is not None
    assert live.combination_problem({"storage_critical_free_percent": 2.0}) is None


# Organisation values (ADR 0042 step 5).


async def _with_organisations(values: dict[int, dict[str, object]]) -> LiveSettings:
    uow = InMemoryUnitOfWork()
    uow.state.organisations[7] = Organisation(7, "Demo", "demo")
    uow.state.organisations[8] = Organisation(8, "Andere", "andere")
    uow.state.settings_version = 1
    uow.state.organisation_settings = values
    live = _live(uow, [])
    await live.refresh()
    return live


async def test_an_organisation_gets_its_own_values_over_the_platform() -> None:
    live = await _with_organisations({7: {"time_format": "12h", "shortfall_horizon_days": 30}})

    own = live.for_organisation(live.organisation_id("demo"))
    other = live.for_organisation(live.organisation_id("andere"))

    assert (own.time_format, own.shortfall_horizon_days) == ("12h", 30)
    assert (other.time_format, other.shortfall_horizon_days) == ("24h", 14)
    assert live.for_organisation(None) is live.settings


async def test_an_organisation_reads_its_own_closure_limits() -> None:
    live = await _with_organisations({7: {"closure_max_retention_days": 45}})

    own = live.retention_limits(7)
    other = live.retention_limits(8)

    assert (own.max_retention.days, own.notice.days) == (45, 14)
    assert (other.max_retention.days, other.notice.days) == (90, 14)


async def test_an_organisation_reads_its_own_deletion_period() -> None:
    live = await _with_organisations({7: {"personal_data_retention_hours": 1}})

    assert live.retention_limits(7).after == timedelta(hours=1)
    assert live.retention_limits(8).after == timedelta(hours=24)


async def test_organisation_values_that_break_a_rule_together_do_not_apply() -> None:
    live = await _with_organisations({7: {"planner_rebook_reminder_days": 20}})  # lapse 14

    assert live.for_organisation(7).planner_rebook_reminder_days == 3
    assert live.organisation_combination_problem(7, {"planner_rebook_reminder_days": 20})
    assert live.organisation_combination_problem(7, {"planner_rebook_reminder_days": 2}) is None


async def test_the_organisation_states_show_the_source() -> None:
    live = await _with_organisations({7: {"time_format": "12h"}})

    states = {s.spec.key: s for s in live.organisation_states(7)}

    assert set(states) == {
        "time_format",
        "admin_timezone",
        "product_footer",
        "staff_dormant_after_days",
        "staff_auto_suspend_enabled",
        "staff_auto_suspend_after_days",
        "shortfall_horizon_days",
        "treatment_buffer_minutes",
        "assignment_start_lease_minutes",
        "request_unresolved_hours",
        "on_demand_admission_lookahead_minutes",
        "planner_rebook_days",
        "planner_rebook_reminder_days",
        "reschedule_proposal_confirm_hours",
        "reschedule_proposal_reminder_hours",
        "reschedule_search_days",
        "reschedule_time_tolerance_minutes",
        "agent_change_requests_enabled",
        "agent_change_request_minutes",
        "agent_change_request_cooldown_minutes",
        "phone_default_region",
        "booking_confirm_window_hours",
        "booking_confirm_cutoff_hours",
        "booking_confirm_reminders",
        "embedded_call_chat_max_chars",
        "test_call_echo_seconds",
        "trial_call_host_email",
        "trial_call_site",
        "join_closes_after_minutes",
        "embedded_call_lobby_late_minutes",
        "video_unavailable_policy",
        "embedded_call_display_name",
        "embedded_call_staff_name",
        "embedded_call_webex_option",
        "privacy_statement_url",
        "personal_data_retention_hours",
        "closure_max_retention_days",
        "closure_max_notice_days",
        "trial_entry_wait_minutes",
        "queue_wait_warning_minutes",
        "queue_wait_target_minutes",
        "booking_wave_minimum",
        "booking_wave_factor",
        "reporting_org_min_cell_size",
        "reporting_staff_view_enabled",
        "reporting_wallboard_wait_alert_minutes",
        "reporting_wallboard_display_links_enabled",
        "reporting_wallboard_link_networks",
        "reporting_wallboard_link_pin_default",
        "reporting_digest_send_hour",
        "reporting_digest_include_numbers",
        "contact_center_queue_service_level_seconds",
        "contact_center_queue_max_wait_seconds",
        "contact_center_agent_capacity_form",
        "contact_center_agent_capacity_conversation",
    }
    assert (states["time_format"].source, states["time_format"].shown) == ("organisation", "12h")
    assert states["admin_timezone"].source == "default"


VIDEO_SOURCES = "webhook_source_networks_video"


async def _with_stored(value: object, environ: dict[str, str] | None = None) -> LiveSettings:
    uow = InMemoryUnitOfWork()
    uow.state.settings_version = 1
    uow.state.platform_settings = {VIDEO_SOURCES: value}
    live = LiveSettings(
        Settings(environment="dev"), environ or {}, PlatformSettingsStore(uow), FixedClock()
    )
    await live.refresh()
    return live


async def test_a_stored_value_the_rules_refuse_is_reported_as_ignored() -> None:
    """ADR 0124 point 3: the default then applies, and its reader must be able to tell why."""
    for refused in ("not-a-network", "0.0.0.0/0", 7):
        live = await _with_stored(refused)

        assert live.settings.webhook_source_networks_video == ""
        assert live.portal_ignored(VIDEO_SOURCES)


async def test_a_stored_value_that_applies_or_none_at_all_is_not_ignored() -> None:
    assert not (await _with_stored("8.8.8.0/24")).portal_ignored(VIDEO_SOURCES)
    assert not (await _with_stored("8.8.8.0/24")).portal_ignored(
        "webhook_source_networks_contact_center"
    )


async def test_a_refused_stored_value_plays_no_part_while_the_environment_sets_the_key() -> None:
    live = await _with_stored("garbage", {VIDEO_SOURCES.upper(): "8.8.8.0/24"})

    assert not live.portal_ignored(VIDEO_SOURCES)


async def test_the_worker_reads_the_absence_an_organisation_allows() -> None:
    live = await _with_organisations({7: {"staff_auto_suspend_after_days": 60}})

    assert staff_absence_allowed(live, "demo") == timedelta(days=60)
    assert staff_absence_allowed(live, "andere") == timedelta(days=180)  # the platform's
    assert staff_absence_allowed(live, None) == timedelta(days=180)
    assert staff_absence_allowed(live, "unknown") == timedelta(days=180)


async def test_an_organisation_that_switches_the_suspension_off_has_no_period() -> None:
    live = await _with_organisations({7: {"staff_auto_suspend_enabled": False}})

    assert staff_absence_allowed(live, "demo") is None
    assert staff_absence_allowed(live, "andere") == timedelta(days=180)


async def test_the_absence_period_stays_below_the_retention_so_suspension_comes_first() -> None:
    live = await _with_organisations({7: {"staff_auto_suspend_after_days": 730}})

    assert live.settings.staff_retention_days == 365
    assert staff_absence_allowed(live, "demo") == timedelta(days=364)
    assert staff_absence_allowed(live, "andere") == timedelta(days=180)


def _production_base(*, allowed: bool = False) -> Settings:
    return Settings(
        environment="prod",
        management_token_key="m" * 40,  # type: ignore[arg-type]
        session_secret="s" * 40,  # type: ignore[arg-type]
        public_base_url="https://afspraak.example.nl",
        embedded_call_production_allowed=allowed,
    )


def _production(*, allowed: bool) -> LiveSettings:
    base = _production_base(allowed=allowed)
    return LiveSettings(base, {}, PlatformSettingsStore(InMemoryUnitOfWork()), FixedClock())


async def test_the_portal_cannot_switch_the_call_page_on_in_production_alone() -> None:
    """ADR 0123 point 18: saving the switch in production needs the host's recorded exception."""
    held = _production(allowed=False)
    assert held.combination_problem({"embedded_call_enabled": True}) is not None
    assert held.combination_problem({"embedded_call_enabled": False}) is None

    recorded = _production(allowed=True)
    assert recorded.combination_problem({"embedded_call_enabled": True}) is None


async def test_a_stored_switch_does_not_apply_in_production_without_the_exception() -> None:
    """Only the held value is ignored and flagged; the other portal values still apply."""
    uow = InMemoryUnitOfWork()
    uow.state.settings_version = 1
    uow.state.platform_settings = {"embedded_call_enabled": True, "admin_session_hours": 4}
    live = LiveSettings(_production_base(), {}, PlatformSettingsStore(uow), FixedClock())

    await live.refresh()

    assert not live.refused
    assert not live.settings.embedded_call_enabled
    assert live.settings.admin_session_hours == 4
    assert live.portal_ignored("embedded_call_enabled")

    recorded = LiveSettings(
        _production_base(allowed=True), {}, PlatformSettingsStore(uow), FixedClock()
    )
    await recorded.refresh()
    assert recorded.settings.embedded_call_enabled
