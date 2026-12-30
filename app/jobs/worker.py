"""Worker process: runs due jobs and proves liveness with a heartbeat file.

Run with ``python -m app.jobs.worker``. Each iteration checks the database, runs due jobs
(``app.jobs.runner``), watches the data volume and reclaims freed database pages
(``app.jobs.housekeeping``, ADR 0040), looks up the latest release when that is due (hourly,
ADR 0029), reports maintenance that has been on too long (ADR 0038), checks every group's
integration chain once per ``integration_check_interval_hours`` (ADR 0065), reconciles stale
tasks and recomputes the health of the connections (ADR 0082), probes the
certificate of the public address when that is due (ADR 0064) and writes the heartbeat.
The worker never pauses for maintenance: confirmed appointments and the privacy jobs go on.
It reloads the portal settings when they changed (ADR 0042 §6); the poll interval follows at
once.
"""

import asyncio
import signal
from contextlib import AsyncExitStack, suppress
from dataclasses import replace
from datetime import datetime, timedelta
from functools import partial

import httpx
import structlog

from app.adapters import internal_ca
from app.adapters.alert_senders import BotSpacePoster, ConfiguredAlertSenders, alert_bots
from app.adapters.background_tasks import cancelled
from app.adapters.clock import SystemClock
from app.adapters.db.engine import (
    engine_for,
    is_reachable,
    set_database_limits,
    set_slow_query_ms,
)
from app.adapters.db.jobs import SqlJobQueue
from app.adapters.db.log_destinations import LogDestinationCredentialStore
from app.adapters.db.maintenance import checkpoint_wal, storage_limits
from app.adapters.db.text_overrides import CachedTextOverrides
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.event_sink import StdoutEventSink
from app.adapters.http_trace import traced_transport
from app.adapters.integrations import (
    Integrations,
    build_integrations,
    sealed_connections,
    secret_box,
    webex_connections,
    webex_fingerprint,
)
from app.adapters.keycloak_directory import DirectoryAddresses, directory_from_settings
from app.adapters.live_settings import LiveSettings
from app.adapters.log_senders import build_sender
from app.adapters.log_shipping import LogShipper, ship_lines, ship_settings
from app.adapters.mail_dns import DnsTxtResolver
from app.adapters.outbound import provider_client
from app.adapters.releases import update_service
from app.adapters.senders import configured_senders, fallback_mail, fallback_sender
from app.adapters.staff_addresses import StoredAddresses
from app.config import Settings, environment, loose_secret_files
from app.domain.address_check import AddressWatch
from app.domain.admin import AdminService
from app.domain.admin_session_service import AdminSessionService
from app.domain.alert_delivery import AlertNotifier
from app.domain.alerts import (
    BOOKING_WAVE_EVENT,
    QUEUE_WAIT_EVENT,
    RECOVERY_EVENT,
    open_conditions,
)
from app.domain.booking_rollup_service import BookingRowRollup
from app.domain.booking_wave import BookingWaveWatch, WaveLimits
from app.domain.call_client import call_page_rule, chosen_client
from app.domain.change_request_service import prune_change_requests
from app.domain.data_migration_runner import DATA_MIGRATIONS, DataMigrationRunner
from app.domain.data_migrations import MigrationState
from app.domain.db_load_service import LoadService
from app.domain.deletion_round import DeletionRound
from app.domain.diagnostics import DiagnosticsService
from app.domain.event_context import set_service, trace_scope
from app.domain.fallback import FallbackService
from app.domain.flow_check import FlowReport, FlowTarget, FlowWatch
from app.domain.group_erase import GroupEraser
from app.domain.held_change_service import HeldChangeWatch
from app.domain.integration import IntegrationService
from app.domain.integration_check import IntegrationCheckService, IntegrationWatch
from app.domain.integration_health import (
    IntegrationHealthService,
    IntegrationHealthWatch,
    TaskReconciler,
)
from app.domain.login_domain_watch import DomainWatch
from app.domain.mail_domain_watch import MailDomainWatch
from app.domain.maintenance_service import MaintenanceWatch
from app.domain.participant_link_service import ParticipantLinkService
from app.domain.platform_settings import PlatformSettingsStore
from app.domain.ports import Clock, UnitOfWork
from app.domain.queue_wait import NotPickedUpWatch, QueueWaitWatch
from app.domain.report_digest_service import DigestRunner
from app.domain.request_dispatch import AttemptEvents, own_connection_of
from app.domain.request_log import RequestEvents
from app.domain.request_recovery import RecoveryWatch
from app.domain.request_watch import WatchResult
from app.domain.retention_sweep import RetentionSweep
from app.domain.scheduling import JoinClient
from app.domain.security_log import SecurityLog
from app.domain.slot_close_service import SlotCloser
from app.domain.staff_directory_service import DirectorySettings, StaffDirectoryService
from app.domain.staff_lifecycle import StaffLifecycleService
from app.domain.system_log import SystemLog
from app.domain.tenant_context import platform_work
from app.domain.tls_check import TlsWatch
from app.domain.update_service import UpdateService
from app.domain.usage_backfill_service import UsageBackfill
from app.domain.usage_report_service import UsageReportService
from app.domain.usage_rollup_service import UsageRollup
from app.domain.webhook_secret_sweep import PreviousSecretSweep
from app.domain.worker_check import WorkerHeartbeat, heartbeat_due
from app.flow_check_wiring import flow_target, run_flow
from app.i18n import Translator, load_catalogues
from app.i18n.dates import configure_clock
from app.jobs.flows import repair_default_flows
from app.jobs.housekeeping import Housekeeping
from app.jobs.messages import MessageComposer
from app.jobs.proxy_log import ProxyLogForwarder
from app.jobs.runner import JobRunner
from app.jobs.usage import backfill_usage, close_slots, roll_up_usage
from app.keys import (
    client_pseudonym_key,
    guest_pseudonym_keys,
    management_token_key,
    management_token_key_previous,
    management_token_keys,
)
from app.logging import configure_logging, set_log_level, warn_loose_secret_files
from app.service_wiring import booking_service, planner_service, request_watch, request_work
from app.web.alert_text import AlertComposer
from app.web.digest_text import compose_digest
from app.web.fallback_text import SpaceTexts

log = structlog.get_logger()


async def run_worker(
    settings: Settings,
    stop: asyncio.Event,
    clock: Clock,
    transport: httpx.AsyncBaseTransport | None = None,
    integrations: Integrations | None = None,
) -> None:
    """Run the poll loop until ``stop`` is set.

    After every iteration in which the database answered, the current time is written to
    ``settings.worker_heartbeat_path``; ``app.jobs.healthcheck`` reads it. Once a minute the
    worker also writes a heartbeat row in the database with its version and job types, which
    the group check reads (ADR 0068). A failing job run is logged and does not stop the loop.

    Args:
        settings: Database, mail and worker settings.
        stop: Set by a signal handler (or a test) to end the loop after the current iteration.
        clock: Source of the current time.
        transport: HTTP transport for outgoing calls (tests); defaults to the network.
        integrations: Explicit adapters (tests); defaults to building them from the settings,
            and rebuilding them when the Webex settings change.
    """
    # Every resource and task registers its close on ``closing`` as it is made, so a start that
    # fails part way closes what had been opened, and every close runs even when another raises.
    async with AsyncExitStack() as closing:
        closing.callback(lambda: log.info("worker.stopped"))  # registered first, so it runs last
        await run_with(closing, settings, stop, clock, transport, integrations)


async def run_with(
    closing: AsyncExitStack,
    settings: Settings,
    stop: asyncio.Event,
    clock: Clock,
    transport: httpx.AsyncBaseTransport | None,
    integrations: Integrations | None,
) -> None:
    """Build the worker and poll until ``stop`` is set (see ``run_worker``).

    Each resource and task registers its close on ``closing`` the moment it exists.
    """
    configure_clock(settings.time_format)
    engine = engine_for(settings)
    closing.push_async_callback(engine.dispose)
    http = httpx.AsyncClient(timeout=15.0, transport=traced_transport(transport))
    closing.push_async_callback(http.aclose)
    # ADR 0124 point 12: the platform APIs, whose host an organisation types in the portal, are
    # reached through the outbound guard at every use; the rest keeps the plain client.
    provider_http = provider_client(15.0, lab=settings.lab, transport=transport)
    closing.push_async_callback(provider_http.aclose)
    # ADR 0034: committed audit events also go to stdout for the log platform.
    uow = SqlUnitOfWork(
        engine,
        secret_box(settings),
        StdoutEventSink(settings.event_envelope),
        usage_enabled=lambda: live.settings.reporting_enabled,  # ADR 0117, read at each write
        usage_to_log=lambda: live.settings.reporting_usage_events_to_log,  # point 15
    )
    # ADR 0042 §6: portal values, reloaded once per loop when settings_version moved; the
    # services below read theirs through ``live`` each time they need them.
    live = LiveSettings(
        settings,
        environment(),
        PlatformSettingsStore(uow),
        clock,
        _apply,
    )
    # ADR 0085: copies of the log lines go to the destinations the superuser configured.
    shipper = LogShipper(
        LogDestinationCredentialStore(engine, secret_box(settings)),
        build_sender,
        uow,
        clock,
        "worker",
        lambda: ship_settings(live.settings),
        enabled=lambda: live.settings.log_shipping_enabled,
        window=lambda: timedelta(minutes=live.settings.security_event_window_minutes),
    )
    ship_lines(closing, shipper)
    security = SecurityLog(
        uow,
        clock,
        lambda: timedelta(minutes=live.settings.security_event_window_minutes),
        max_sources=lambda: live.settings.security_event_max_sources,
    )

    system_log = SystemLog(uow, clock)

    version = settings.app_version
    # ADR 0068: every request to Webex and WxCC becomes a system event of the booking.
    request_log = RequestEvents(uow, clock, version)

    health = IntegrationHealthService(uow, clock, lambda: live.settings.health_policy())

    # ADR 0123 step 6b: the one call-page question, built once; the switch is read at every call.
    uses_page = call_page_rule(lambda: live.settings.embedded_call_enabled)

    def build_runner(
        current: Settings,
    ) -> tuple[Integrations, JobRunner, IntegrationWatch, IntegrationHealthWatch]:
        wired = integrations or build_integrations(
            current,
            engine,
            http,
            clock,
            security,
            request_log,
            provider_http=provider_http,
            probe_timeout=lambda: timedelta(
                seconds=live.settings.integration_probe_timeout_seconds
            ),
            uses_page=uses_page,
            session_days=lambda: live.settings.contact_center_check_session_days,
            trial_account_of=live.trial_account,
        )
        # ADR 0065 step 2: the automatic group check, with the checker of this wiring.
        watch = IntegrationWatch(
            IntegrationCheckService(
                uow,
                clock,
                AdminService(uow, clock),
                wired.checker,
                system_log,
                version=version,
                heartbeat_max_age=timedelta(seconds=settings.worker_heartbeat_max_age_seconds),
                overdue_after=lambda: timedelta(minutes=live.settings.job_overdue_minutes),
            ),
            clock,
            lambda: timedelta(hours=live.settings.integration_check_interval_hours),
        )
        work = request_work(clock, live)
        integration = IntegrationService(
            uow,
            clock,
            AdminService(uow, clock),
            version,
            work=AttemptEvents(
                work,
                lambda: live.settings.contact_center_reconcile_minutes,
                own_connection_of(sealed_connections(engine, settings)),
            ),
        )
        # ADR 0082 point 11: bookings to the own queue when the contact center fails.
        fallback = FallbackService(
            uow,
            clock,
            AdminService(uow, clock),
            integration,
            BotSpacePoster(
                alert_bots(engine, settings), http, settings.webex_api_base_url, request_log
            ),
            SpaceTexts(
                Translator(load_catalogues(), CachedTextOverrides(uow)).gettext,
                settings.public_base_url,
            ),
        )
        # ADR 0121 step 6b: contact-center work the platform failed goes back with a notice.
        integration.set_requeue_handler(fallback.dispatch_failed)

        # ADR 0082 points 6 and 7: reconcile stale tasks, then recompute the health.
        health_watch = IntegrationHealthWatch(
            TaskReconciler(
                uow,
                clock,
                wired.dispatchers,
                integration,
                lambda: timedelta(minutes=live.settings.task_reconcile_after_minutes),
                wired.organisations,
            ),
            health,
            clock,
            lambda: timedelta(minutes=live.settings.task_reconcile_interval_minutes),
            fallback.sweep,
        )
        return (
            wired,
            JobRunner(
                SqlJobQueue(engine),
                uow,
                clock,
                configured_senders(uow, provider_http, lambda: live.settings),
                MessageComposer(
                    Translator(load_catalogues(), CachedTextOverrides(uow)),
                    management_token_key(settings),
                    settings.public_base_url,
                    management_token_key_previous(settings),
                ),
                video=wired.video,
                dispatchers=wired.dispatchers,
                organisations=wired.organisations,
                organisation_video=wired.organisations,
                security=security,
                request_work=work,
                reconcile_minutes=lambda: live.settings.contact_center_reconcile_minutes,
                meeting_retries=lambda: live.settings.meeting_retry_attempts,
                uses_page=uses_page,
                # ADR 0123 point 7: the guest renamed at the purge, under both keys in a rotation.
                guest_keys=lambda: guest_pseudonym_keys(settings),
                integration=integration,
                fallback=fallback,
                retention=lambda: live.settings.event_retention,
                clock_style=lambda organisation: live.for_organisation(organisation).time_format,
                product_footer=lambda organisation: (
                    live.for_organisation(organisation).product_footer
                ),
                # ADR 0023 step 2: only where the deployment runs the machine API at all.
                change_requests=lambda organisation: (
                    live.for_organisation(organisation).takes_change_requests
                ),
                after_purge=lambda: checkpoint_wal(engine),
            ),
            watch,
            health_watch,
        )

    wired, runner, watch, health_watch = build_runner(settings)
    wired_with = webex_fingerprint(settings)
    heartbeat_at: datetime | None = None
    diagnostics = DiagnosticsService(
        uow,
        clock,
        AdminService(uow, clock),
        lambda: timedelta(hours=live.settings.diagnostic_mode_hours),
    )
    eraser = GroupEraser(uow, clock, lambda: timedelta(days=live.settings.group_erase_after_days))
    sessions = AdminSessionService(uow, clock)
    links = ParticipantLinkService(uow, clock)

    async def clean_sessions() -> int:
        """Delete the ended admin sessions and the lapsed participant link sessions."""
        admin = await sessions.clean(timedelta(hours=live.settings.admin_session_hours))
        return admin + await links.clean()

    async def prune_requests() -> int:
        """Delete change requests past ``agent_change_request_retention_days`` (ADR 0023)."""
        keep = timedelta(days=live.settings.agent_change_request_retention_days)
        return await prune_change_requests(uow, clock, keep)

    planner = planner_service(
        uow, clock, AdminService(uow, clock), booking_service(uow, clock, settings, live), live
    )

    staff_lifecycle = StaffLifecycleService(uow, clock)
    # ADR 0106 point 10: a replaced platform suffix stays until no account of the provider
    # carries it; only the provider can say, so the worker asks it.
    directory_service = StaffDirectoryService(
        uow,
        clock,
        AdminService(uow, clock),
        directory_from_settings(settings),
        lambda: DirectorySettings(
            live.settings.staff_directory_enabled,
            live.settings.oidc_entitlement_prefix,
            live.settings.staff_invite_expiry_days,
            live.settings.bundled_idp_login_suffix,
        ),
    )
    watchdog = request_watch(uow, clock, live)

    async def watch_requests() -> WatchResult:
        """Run the request watchdog, then fence contact-center attempts in doubt (6b)."""
        result = await watchdog.run()
        fenced = await runner.requests.fence_round() if runner.requests else 0
        return replace(result, changed=result.changed + fenced)

    async def suspend_staff() -> int:
        """Suspend the staff who stayed away longer than their organisations allow (ADR 0046)."""
        return await staff_lifecycle.suspend_inactive(partial(staff_absence_allowed, live))

    async def erase_staff() -> int:
        """Erase the staff records without a login for ``staff_retention_days`` (ADR 0046)."""
        return await staff_lifecycle.erase_inactive(
            timedelta(days=live.settings.staff_retention_days)
        )

    housekeeping = Housekeeping.for_database(
        engine,
        uow,
        clock,
        lambda: storage_limits(live.settings),
        settings.database_url,
        diagnostics.brake,
        eraser.run,
        RetentionSweep(uow, clock, live.retention_limits, lambda: runner.types).run,
        clean_sessions,
        erase_staff,
        BookingRowRollup(
            uow, clock, lambda: timedelta(days=live.settings.booking_row_retention_days)
        ).run,
        prune_requests,
        planner.run_automatic,
        watch_requests,
        PreviousSecretSweep(
            uow,
            clock,
            sealed_connections(engine, settings),
            lambda: timedelta(minutes=live.settings.webhook_secret_overlap_minutes),
            webex_connections(engine, settings),
        ).run,
        release_suffixes=directory_service.release_unused_suffixes,
        suspend_staff=suspend_staff,
        load=LoadService(
            uow, clock, "worker", lambda: timedelta(days=live.settings.load_retention_days)
        ),
        advance_purges=DeletionRound(uow, clock, live.retention_limits, lambda: runner.types).run,
    )
    # ADR 0117: usage facts into the hourly table, and the retention of both.
    usage = UsageRollup(
        uow,
        clock,
        lambda: timedelta(minutes=live.settings.reporting_rollup_interval_minutes),
        lambda: live.settings.reporting_event_retention_days,
        lambda: live.settings.reporting_retention_months,
    )
    backfill = UsageBackfill(uow, clock, lambda: live.settings.reporting_enabled)
    slot_closer = SlotCloser(
        uow, clock, lambda: timedelta(minutes=live.settings.reporting_rollup_interval_minutes)
    )
    updates = update_service(settings, uow, clock, http, live=lambda: live.settings)
    maintenance = MaintenanceWatch(
        uow,
        clock,
        system_log,
        alert_after=lambda: timedelta(hours=live.settings.maintenance_alert_hours),
        repeat=lambda: timedelta(hours=live.settings.maintenance_alert_repeat_hours),
    )
    tls = TlsWatch(
        uow,
        clock,
        internal_ca.certificate_probe(settings),
        SystemLog(uow, clock),
        public_base_url=settings.public_base_url,
        interval=lambda: timedelta(hours=live.settings.tls_check_interval_hours),
        warn_within=lambda: timedelta(days=live.settings.tls_expiry_warning_days),
        repeat=lambda: timedelta(hours=live.settings.tls_alert_repeat_hours),
    )
    # ADR 0129 steps 3 and 4: the bundled proxy's own lines, masked, into this process's log,
    # and a security event when one caller has many WAF findings.
    proxy_lines = ProxyLogForwarder.on_volume(
        settings.proxy_status_dir,
        client_pseudonym_key(settings),
        clock,
        security,
        burst_findings=lambda: live.settings.waf_burst_findings,
        burst_period=lambda: timedelta(minutes=live.settings.waf_burst_minutes),
        max_callers=lambda: live.settings.security_event_max_sources,
    )
    # ADR 0086: the round trip to the public address, on the certificate's cycle.
    address = AddressWatch(
        uow,
        clock,
        internal_ca.instance_probe(settings, transport),
        SystemLog(uow, clock),
        public_base_url=settings.public_base_url,
        webhook_base_url=settings.webhook_base_url,
        interval=lambda: timedelta(hours=live.settings.tls_check_interval_hours),
        repeat=lambda: timedelta(hours=live.settings.tls_alert_repeat_hours),
        enabled=settings.public_address_check_enabled,
    )
    # ADR 0061 OV-7: a warning alert when an own queue waits longer than the organisation allows.
    waits = QueueWaitWatch(
        uow,
        clock,
        system_log,
        threshold=lambda organisation: timedelta(
            minutes=live.for_organisation(
                live.organisation_id(organisation)
            ).queue_wait_warning_minutes
        ),
        reported=partial(_open_groups, uow, QUEUE_WAIT_EVENT),
    )
    # ADR 0139 point 12: the test group's trial booking, after an update and on an interval.
    flow = FlowWatch(
        uow,
        clock,
        system_log,
        partial(_flow_run, uow),
        lambda: flow_target(live.settings),
        lambda: timedelta(hours=live.settings.flow_check_interval_hours),
        version,
    )
    flow_runs: set[asyncio.Task[None]] = set()
    closing.push_async_callback(_stop_flow_runs, flow_runs)
    # ADR 0043 point 8: one system event per own-queue booking nobody claimed in time.
    unpicked = NotPickedUpWatch(uow, clock, system_log)
    # ADR 0121 step 5e: an alert while a service has work in recovery.
    recovery = RecoveryWatch(uow, system_log, partial(_open_groups, uow, RECOVERY_EVENT))
    # ADR 0160: an alert when a service gets far more new bookings than usual.
    waves = BookingWaveWatch(
        uow,
        clock,
        system_log,
        partial(_wave_limits, live),
        partial(_open_groups, uow, BOOKING_WAVE_EVENT),
    )
    # ADR 0082 point 9: the open alerts to their email addresses and Webex spaces.
    alert_senders = ConfiguredAlertSenders(
        configured_senders(uow, provider_http, lambda: live.settings),
        lambda: fallback_sender(live.settings),
        alert_bots(engine, settings),
        http,
        settings.webex_api_base_url,
        request_log,
    )
    alert_composer = AlertComposer(
        Translator(load_catalogues(), CachedTextOverrides(uow)).gettext,
        settings.public_base_url,
        version,
        settings.admin_timezone,
    )
    notifier = AlertNotifier(
        uow,
        clock,
        alert_senders,
        alert_composer,
        lambda: timedelta(hours=live.settings.alert_repeat_hours),
        lambda: timedelta(hours=live.settings.signal_open_hours),
        lambda: live.settings.alert_events_read,
        lambda: timedelta(days=live.settings.alert_recipient_confirm_days),
    )
    # ADR 0162 step 4: tells who may stop a heavy change, and ends its waiting time.
    held_changes = HeldChangeWatch(
        uow,
        clock,
        alert_senders,
        alert_composer,
        lambda: live.settings.approval_policy,
        management_token_keys(settings),
    )
    # ADR 0117 point 16: the digest mails of the usage reports, to staff who hold reports.view.
    digest_texts = Translator(load_catalogues(), CachedTextOverrides(uow))
    digest = DigestRunner(
        uow,
        clock,
        UsageReportService(
            uow,
            AdminService(uow, clock),
            clock,
            lambda: live.settings.reporting_min_cell_size,
            lambda organisation: live.for_organisation(organisation).reporting_org_min_cell_size,
        ),
        configured_senders(uow, provider_http, lambda: live.settings),
        StoredAddresses(uow, DirectoryAddresses(directory_from_settings(settings))),
        lambda content, locale: compose_digest(content, digest_texts.gettext, locale),
        settings.public_base_url,
        lambda organisation: live.for_organisation(organisation).reporting_digest_send_hour,
        lambda organisation: live.for_organisation(organisation).reporting_digest_include_numbers,
        lambda: live.settings.reporting_digest_late_hours,
        settings.admin_timezone,
    )
    # ADR 0083 point 12: the TXT records of the routing login domains.
    domains = DomainWatch(
        uow,
        clock,
        DnsTxtResolver(),
        SystemLog(uow, clock),
        interval=lambda: timedelta(hours=live.settings.idp_domain_recheck_hours),
        grace=lambda: timedelta(days=live.settings.idp_domain_grace_days),
        production=settings.environment == "prod",
    )
    # ADR 0073 step 2: SPF, DKIM and DMARC of the sender domains in use.
    mail_domains = MailDomainWatch(
        uow,
        clock,
        DnsTxtResolver(),
        SystemLog(uow, clock),
        interval=lambda: timedelta(hours=live.settings.mail_domain_recheck_hours),
        fallback_sender=lambda: config.sender if (config := fallback_mail(live.settings)) else None,
    )
    log.info(
        "worker.started",
        poll_seconds=settings.worker_poll_seconds,
        fallback_mail=fallback_mail(settings) is not None,
        video_enabled=wired.video is not None,
        dispatch_enabled=wired.dispatch_configured,
        release_check=settings.update_repository is not None or bool(settings.update_index_url),
    )
    await repair_default_flows(uow)  # ADR 0121 step 2e: groups an older image created
    while not stop.is_set():
        if await is_reachable(engine):
            if await live.refresh():  # the release repository or token may have changed
                updates = update_service(
                    live.settings, uow, clock, http, live=lambda: live.settings
                )
                if webex_fingerprint(live.settings) != wired_with:  # ADR 0042 step 6b
                    wired, runner, watch, health_watch = build_runner(live.settings)
                    wired_with = webex_fingerprint(live.settings)
            # One trace per round for housekeeping; every job gets its own inside it. The
            # round works across organisations (sweeps, rollups, checks): platform work in
            # the second lock's terms (ADR 0138 point 6); each job is narrowed again.
            with trace_scope(), platform_work():
                try:
                    await runner.run_due()
                except Exception as exc:  # e.g. schema not migrated yet; keep the loop alive
                    log.warning("worker.run_failed", error=type(exc).__name__)
                # Before the group check, which reads it (ADR 0068).
                heartbeat_at = await _heartbeat(uow, clock, runner, version, heartbeat_at)
                await housekeeping.run()
                await backfill_usage(backfill)  # ADR 0117: bounded, until complete
                await close_slots(slot_closer)  # ADR 0117 step 3; logs, never raises
                await roll_up_usage(usage)  # ADR 0117; logs a failure, never raises
                await _check_releases(updates, uow, clock, live)
                await _watch_maintenance(maintenance)
                await _watch_certificate(tls)
                await _watch_address(address)
                await _watch_domains(domains)
                await _watch_mail_domains(mail_domains)
                await _check_integrations(watch)
                await _watch_health(health_watch)
                await _notify(notifier)
                await _watch_held_changes(held_changes)
                await _digest(digest, digest_texts)
                await _watch_waits(waits)
                _start_flow_check(flow, flow_runs)
                await _watch_unpicked(unpicked)
                await _watch_recovery(recovery)
                await _watch_waves(waves)
            settings.worker_heartbeat_path.write_text(clock.now().isoformat())
        # Reads a file; only a burst writes to the database, and a failure is logged.
        await proxy_lines.run()
        with suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=live.settings.worker_poll_seconds)


async def _stop_flow_runs(runs: set[asyncio.Task[None]]) -> None:
    """Cancel the flow checks still running and wait for them (an update restarts the worker)."""
    await asyncio.gather(*(cancelled(run, "flow_check") for run in tuple(runs)))


def staff_absence_allowed(live: LiveSettings, organisation: str | None) -> timedelta | None:
    """Return how long an absence one organisation lets last, or ``None`` when it is off.

    ``None`` as the organisation is the platform's own value, for a person without one; an
    organisation the settings do not know falls back to the platform's value. The period never
    reaches the platform retention (one day less at most), so a person is suspended before the
    retention erases the record, whatever an organisation sets (ADR 0046 point 9b).
    """
    own = (
        live.settings
        if organisation is None
        else live.for_organisation(live.organisation_id(organisation))
    )
    if not own.staff_auto_suspend_enabled:
        return None
    days = min(own.staff_auto_suspend_after_days, live.settings.staff_retention_days - 1)
    return timedelta(days=days)


def _apply(current: Settings) -> None:
    """Follow changed portal values that live outside the services: log level, clock style."""
    set_log_level(current.log_level)
    set_slow_query_ms(current.sql_slow_ms)
    set_database_limits(current)
    configure_clock(current.time_format)


async def _check_releases(
    updates: UpdateService, uow: UnitOfWork, clock: Clock, live: LiveSettings
) -> None:
    """Look up the latest release when due, then run one batch of the data migrations.

    Both belong to the update path (ADR 0116 point 8); a failure of either is logged and never
    stops the loop. The runner keeps no state of its own (the progress is in the database), so it
    is built for each round and reads the batch size and the retry wait as they are now.
    """
    try:
        if await updates.check_if_due():
            log.info("updates.checked", current=str(updates.current or "none"))
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("updates.check_failed", error=type(exc).__name__)
    await _run_data_migrations(
        DataMigrationRunner(
            uow,
            DATA_MIGRATIONS,
            clock,
            lambda: live.settings.data_migration_batch_rows,
            lambda: timedelta(minutes=live.settings.data_migration_retry_minutes),
        )
    )


async def _run_data_migrations(runner: DataMigrationRunner) -> None:
    """Run one batch of the long data migrations; a failure is logged, never fatal."""
    try:
        progress = await runner.run_round()
    except Exception as exc:  # e.g. the schema is not migrated yet; the next round tries again
        log.warning("data_migration.round_failed", error=type(exc).__name__)
        return
    if progress is None:
        return
    if progress.state is MigrationState.FAILED:
        log.warning(
            "data_migration.failed", step=progress.name, error=progress.error, done=progress.done
        )
    else:
        log.info(
            "data_migration.progress",
            step=progress.name,
            done=progress.done,
            total=progress.total or 0,
            finished=progress.state is MigrationState.DONE,
        )


async def _watch_maintenance(watch: MaintenanceWatch) -> None:
    """Report long maintenance; a failure is logged and never stops the loop."""
    try:
        hours = await watch.check()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("maintenance.watch_failed", error=type(exc).__name__)
        return
    if hours is not None:
        log.warning("maintenance.overdue", hours=hours)


async def _heartbeat(
    uow: UnitOfWork, clock: Clock, runner: JobRunner, version: str, last: datetime | None
) -> datetime | None:
    """Write the heartbeat row once a minute (ADR 0068); a failure is logged, never fatal."""
    now = clock.now()
    if not heartbeat_due(last, now):
        return last
    try:
        async with uow.locked() as tx:
            await tx.save_worker_heartbeat(
                WorkerHeartbeat(now, version, tuple(sorted(t.value for t in runner.types)))
            )
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("worker.heartbeat_failed", error=type(exc).__name__)
        return last
    return now


async def _watch_certificate(watch: TlsWatch) -> None:
    """Probe the public address's certificate when due; a failure never stops the loop."""
    try:
        check = await watch.check_if_due()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("tls.watch_failed", error=type(exc).__name__)
        return
    if check is not None and not check.ok:
        log.warning("tls.certificate", finding=check.finding.value, host=check.host)


async def _notify(notifier: AlertNotifier) -> None:
    """Deliver the due alerts when a run is due (ADR 0082 point 9); never stops the loop.

    Each failed delivery is a system event (``alert.delivery_failed``) of the notifier itself.
    """
    try:
        await notifier.run()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("alert.notify_failed", error=type(exc).__name__)


async def _watch_held_changes(watch: HeldChangeWatch) -> None:
    """Tell the recipients of a heavy change and end its wait (ADR 0162); never stops the loop."""
    try:
        await watch.run()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("held_change.watch_failed", error=type(exc).__name__)


async def _digest(runner: DigestRunner, texts: Translator) -> None:
    """Send the digests that are due; a failure is logged and never stops the loop (ADR 0117)."""
    try:
        await texts.refresh()
        run = await runner.run()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("reports.digest_run_failed", error=type(exc).__name__)
        return
    for error in run.errors:
        log.warning("reports.digest_failed", error=error)
    if run.no_channel:
        log.warning("reports.digest_no_mail_channel", digests=run.no_channel)
    if run.digests:
        log.info(
            "reports.digest_run",
            digests=run.digests,
            sent=run.sent,
            skipped=run.skipped,
            late=run.late,
            failed=run.failed,
        )


async def _watch_health(watch: IntegrationHealthWatch) -> None:
    """Reconcile stale tasks and recompute the health when due; a failure never stops the loop.

    Transitions are system events (``integration.health``, ``integration.webhooks_missing``),
    written by the services themselves.
    """
    try:
        await watch.run()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("integration.health_watch_failed", error=type(exc).__name__)


async def _watch_domains(watch: DomainWatch) -> None:
    """Re-check the routing login domains when due; a failure never stops the loop.

    A changed state is a system event (``idp.domain_check``), written by the watch itself.
    """
    try:
        await watch.run()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("idp.domain_watch_failed", error=type(exc).__name__)


async def _watch_mail_domains(watch: MailDomainWatch) -> None:
    """Re-check the sender domains when due; a failure never stops the loop.

    A verdict that got worse is a system event (``mail.domain_check``), written by the watch.
    """
    try:
        await watch.run()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("mail.domain_watch_failed", error=type(exc).__name__)


async def _watch_address(watch: AddressWatch) -> None:
    """Probe the public address's round trip when due; a failure never stops the loop."""
    try:
        checks = await watch.check_if_due()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("address.watch_failed", error=type(exc).__name__)
        return
    for check in checks:
        if not check.ok:
            log.warning("address.round_trip", finding=check.finding.value, kind=check.kind.value)


async def _check_integrations(watch: IntegrationWatch) -> None:
    """Check the groups that are due; a failure is logged and never stops the loop."""
    try:
        checked = await watch.run()
    except Exception as exc:  # e.g. schema not migrated yet, or a platform adapter crashed
        log.warning("integration.check_failed", error=type(exc).__name__)
        return
    if checked:
        log.info("integration.checked", groups=len(checked))


async def _flow_run(uow: UnitOfWork, target: FlowTarget) -> FlowReport:
    """Run the synthetic booking; a group that joins by the browser also checks ``launchApp``."""
    async with uow.read() as tx:
        group = await tx.get_group(target.group)
    browser = group is not None and chosen_client(group) is JoinClient.BROWSER
    return await run_flow(replace(target, expect_launch_app=browser))


def _start_flow_check(watch: FlowWatch, running: set[asyncio.Task[None]]) -> None:
    """Start the synthetic booking in the background if none is running; never blocks the loop.

    It waits for mail and for the meeting for a minute or more, which is too long for a loop that
    sends messages and makes meetings.
    """
    if running:
        return

    async def run() -> None:
        try:
            await watch.check()  # a run that breaks is recorded by the watch itself
        except Exception as exc:  # the event could not be read or written (e.g. not migrated)
            log.warning("flow.check_failed", error=type(exc).__name__)

    task = asyncio.create_task(run())
    running.add(task)
    task.add_done_callback(running.discard)


async def _open_groups(uow: UnitOfWork, action: str) -> set[str]:
    """Return the groups with an open alert of ``action``: a restarted watch continues there."""
    return {a.group for a in await open_conditions(uow, action) if a.group}


def _wave_limits(live: LiveSettings, organisation: str) -> WaveLimits:
    """Return when the new bookings of a day are a wave in ``organisation`` (ADR 0160)."""
    own = live.for_organisation(live.organisation_id(organisation))
    return WaveLimits(own.booking_wave_minimum, own.booking_wave_factor)


async def _watch_waves(watch: BookingWaveWatch) -> None:
    """Record the services whose wave of bookings started or ended; never stops the loop."""
    try:
        changed = await watch.check()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("booking.wave_watch_failed", error=type(exc).__name__)
        return
    if changed:
        log.info("booking.wave_changed", groups=len(changed))


async def _watch_recovery(watch: RecoveryWatch) -> None:
    """Record the services whose work in recovery started or ended; never stops the loop."""
    try:
        changed = await watch.check()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("requests.recovery_watch_failed", error=type(exc).__name__)
        return
    if changed:
        log.info("requests.recovery_changed", groups=len(changed))


async def _watch_waits(watch: QueueWaitWatch) -> None:
    """Record the queues that crossed the wait threshold; a failure never stops the loop."""
    try:
        crossed = await watch.check()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("queue.wait_watch_failed", error=type(exc).__name__)
        return
    if crossed:
        log.info("queue.wait_crossed", groups=len(crossed))


async def _watch_unpicked(watch: NotPickedUpWatch) -> None:
    """Record the own-queue bookings nobody claimed in time; a failure never stops the loop."""
    try:
        found = await watch.check()
    except Exception as exc:  # e.g. schema not migrated yet
        log.warning("queue.unpicked_watch_failed", error=type(exc).__name__)
        return
    if found:
        log.info("queue.unpicked_found", bookings=found)


async def _main() -> None:
    """Configure logging, install SIGTERM/SIGINT handlers and run the loop."""
    settings = Settings()
    set_service("worker")
    configure_logging(settings.log_level, envelope=settings.event_envelope)
    warn_loose_secret_files(loose_secret_files(environment()))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await run_worker(settings, stop, clock=SystemClock())


if __name__ == "__main__":
    asyncio.run(_main())
