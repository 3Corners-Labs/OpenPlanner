"""Command-line entry point for operators and demos.

Usage:
    ``python -m app.cli seed-demo``     create the demo organisations and groups
    ``python -m app.cli seed-closures``  add the closure examples (e2e pages); not in production
    ``python -m app.cli seed-demonstration``  add the demonstration fixture of ADR 0121 to the
        service ``demo`` (the immediate pages of the e2e stack); not in production
    ``python -m app.cli seed-gated-records``  write one record of each kind the rollback gate
        holds back (the upgrade matrix's ``rollback`` mode, ADR 0121 A30); not in production
    ``python -m app.cli seed --upgrade-fixture [--bookings N]``  fill a migrated, empty database
        with the generated data of the upgrade fixture (ADR 0116 point 7); not in production
    ``python -m app.cli upgrade-check [--save STATE] [--compare STATE]``  read the state of the
        database for the upgrade matrix; with ``--compare`` exit 1 on a broken invariant
    ``python -m app.cli authz-matrix``  print the authorisation matrix (docs/authorization.md)
    ``python -m app.cli admin-map``  print the admin structure (docs/admin-map.md, ADR 0047)
    ``python -m app.cli register-webhooks [--update-secret]``  register Webex webhooks and the WxCC
        subscription; ``--update-secret`` gives them a rotated installation secret (ADR 0124)
    ``python -m app.cli wxcc-check``  probe every Webex/WxCC call; status and missing scope
    ``python -m app.cli wxcc-config-check``  compare WxCC's routing configuration per group
    ``python -m app.cli wxcc-sample-flow --group SLUG [--queue VALUE=QUEUE] [--fallback-queue Q]``
        print an importable Flow Designer flow for the group's work items (runbook section 3)
    ``python -m app.cli version``  the release and commit this image was built from (ADR 0052)
    ``python -m app.cli client-pseudonym ADDRESS``  the pseudonym security events use for an
        IP address the security team already has (ADR 0053); there is no way back
    ``python -m app.cli settings list``  every setting with its class, source and lock (ADR 0042)
    ``python -m app.cli settings show KEY``  one setting in detail; secrets only set/not set
    ``python -m app.cli settings-doc``  print the settings reference (docs/settings.md)
    ``python -m app.cli logging-doc``  print the logging reference (docs/logging.md, ADR 0103)
    ``python -m app.cli reporting-doc``  print the metric catalogue (docs/reporting.md, ADR 0117)
    ``python -m app.cli reporting-api-doc``  print the usage API reference (docs/reporting-api.md)
    ``python -m app.cli usage-backfill``  turn existing bookings into usage facts (ADR 0117 point 5)
    ``python -m app.cli init [--out PATH]``  generate the bootstrap keys (secrets/secrets.env)

Host updater (ADR 0029; run inside the ``web`` container by ``scripts/updater``):
    ``python -m app.cli update-claim``  claim the waiting request: ``id action target from``
    ``python -m app.cli upgrade-path-check [--image-version V] [--stop V]``  refuse to migrate a
        database last run by a version older than the image's ``MIN_UPGRADE_FROM`` (ADR 0116
        point 6): ``upgrade_path_required``, naming the stop; the web start-up and the updater
        run it before ``alembic upgrade``
    ``python -m app.cli update-progress ID STEP``  record the step it starts (ADR 0048)
    ``python -m app.cli update-report ID STATUS [REASON]``  record the outcome
    ``python -m app.cli backup-db [NAME] [--prune]``  back up the database, delete old backups
    ``python -m app.cli restore-db NAME``  put a backup back (application stopped)
    ``python -m app.cli maintenance on|off|status [--reason R] [--by host-updater]``
        maintenance mode of the whole installation (ADR 0038)
    ``python -m app.cli webhooks-list``  list every registration: current, stale or foreign
    ``python -m app.cli webhooks-reset [--yes] [--reregister]``  delete stale registrations
    ``python -m app.cli webhooks-reset --organisation SLUG [--yes]``  the same for one
        organisation's own Webex addresses only (ADR 0131 point 8); nothing at the installation's
        address or another organisation's is touched
    ``python -m app.cli webhooks-health``  token expiry and a signed delivery self-test

Settings (ADR 0042 §10; changes audited as ``system:cli``):
    ``python -m app.cli settings list|show KEY``  every setting with class, source and lock
    ``python -m app.cli settings set KEY VALUE [--hours N]``  change a class C setting
    ``python -m app.cli settings reset KEY|--all-class-c``  back to the default

When nobody can log in (ADR 0042 §8, §10; host access is the authorisation):
    ``python -m app.cli oidc-check``  check the login configuration and print the claim mapping
    ``python -m app.cli oidc-check --idp KEY``  check one organisation identity provider (ADR 0083)
    ``python -m app.cli idp disable KEY``  switch one organisation provider off, as ``system:cli``
    ``python -m app.cli tls-check [--host H] [--port P]``  the certificate of the public address
        (ADR 0064): stored for System status; with ``--host`` another server, stored nowhere
    ``python -m app.cli address-check``  the round trip to ``PUBLIC_BASE_URL`` through the proxy
        (ADR 0086): stored for System status; exits 1 on a finding;
        ``--ca-file`` trusts only that CA
    ``python -m app.cli evidence [--format markdown|json] [--out DIR]``  one report (WP-C2) of
        the version, ``oidc-check``, ``address-check``, ``tls-check``, the configured external
        hosts, the log destinations, the retention counts, the key rotation and every setting
        with class and source; secrets only as set or not set. Exits 1 when a section failed
    ``python -m app.cli rekey``  seal every stored secret again under the current
        ``SETTINGS_ENCRYPTION_KEY`` after a rotation (ADR 0094); idempotent, one audit event
    ``python -m app.cli purge-overdue [--dry-run]``  purge the personal data past its purge
        moment now (the nightly sweep does this too); ``--dry-run`` only counts per group
    ``python -m app.cli sessions end-all --reason restore|secret_rotated|cli``  end every admin
        session now (ADR 0098), one audit event as ``system:cli``; the updater runs it after a
        restore
    ``python -m app.cli closure start (--group SLUG | --organisation SLUG) --notice-nl TEXT
    --notice-en TEXT [--end ISO]``  emergency closure (ADR 0024), audited as ``system:cli``
    ``python -m app.cli closure lift (--group SLUG | --organisation SLUG)``  end it now

Run them inside the ``web`` container (``docker compose exec web ...``): they share its
database (one token store) and its secrets. The webhook commands store their last result for
the admin portal's integrations page.
"""

import argparse
import asyncio
import dataclasses
import json
import ssl
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from cryptography.exceptions import InvalidTag

from app.adapters import internal_ca
from app.adapters.bootstrap import (
    DEFAULT_PATH,
    InitRefusedError,
    remaining_variables,
    write_secrets,
)
from app.adapters.clock import SystemClock
from app.adapters.db.backup import (
    backup_database,
    database_path,
    prune_backups,
    restore_database,
)
from app.adapters.db.configuration_package import (
    environment_values,
)
from app.adapters.db.demonstration_stack import IMMEDIATE_FORM, seed_demonstration_stack
from app.adapters.db.engine import create_engine
from app.adapters.db.gated_records import write_gated_records
from app.adapters.db.maintenance import checkpoint_wal
from app.adapters.db.reports import ReportStore
from app.adapters.db.rotation import rotation_status
from app.adapters.db.sealed import rekey_database
from app.adapters.db.seed import DEMO_SLUG, seed_closure_examples, seed_demo, seed_flow_examples
from app.adapters.db.uow import SqlUnitOfWork
from app.adapters.db.updates import last_running_version
from app.adapters.db.upgrade_fixture import (
    FixtureState,
    compare_states,
    inspect_fixture,
    seed_upgrade_fixture,
)
from app.adapters.diagnostics import CheckResult, format_report, passed, run_checks
from app.adapters.evidence import (
    address_section,
    collector_failed,
    hosts_section,
    logs_section,
    oidc_section,
    retention_section,
    rotation_section,
    settings_section,
    tls_section,
    version_section,
)
from app.adapters.instance_probe import HttpxInstanceProbe
from app.adapters.integrations import build_integrations, installation_box, secret_box
from app.adapters.live_settings import LiveSettings
from app.adapters.oidc import claim_mapping, login_claims
from app.adapters.oidc_check import OidcInspection, OidcTarget, inspect_oidc
from app.adapters.outbound import (
    OutboundRefusedError,
    Resolver,
    guarded_request,
    system_resolver,
)
from app.adapters.registrations import (
    Listing,
    delete_stale,
    format_listing,
)
from app.adapters.releases import update_service
from app.adapters.service_app_check import service_app_check
from app.adapters.settings_report import (
    combination_problem,
    describe,
    effective,
    format_list,
    format_one,
    locked_keys,
)
from app.adapters.signing_keys import EcSigningKeys
from app.adapters.webex_auth import AuthorizedClient, TokenHealth, WebexTokens
from app.adapters.webhook_checks import (
    WebhookTargets,
    can_list_registrations,
    check_registrations,
    run_delivery_test,
    webhook_targets,
)
from app.adapters.webhook_registration import (
    register_webex,
    register_wxcc,
    renewal_line,
    secret_update,
    update_webex_secrets,
)
from app.adapters.webhook_selftest import delivery_checks
from app.adapters.wxcc import DESCRIPTOR, channel_and_address, wxcc_mapping
from app.adapters.wxcc_config import GroupRouting, check_groups, fetch_config, region_check
from app.adapters.wxcc_sample_flow import Route, sample_flow
from app.cli_config import add_arguments as add_document_arguments
from app.cli_config import package_service
from app.cli_config import passphrase_from as _passphrase
from app.cli_config import render_schema as render_config_schema
from app.cli_config import run as run_document
from app.cli_config import write_private as _write_private
from app.config import Settings, environment
from app.domain.address_check import AddressWatch
from app.domain.admin import AdminService
from app.domain.admin_session_service import AdminSessionService
from app.domain.admin_sessions import EndReason
from app.domain.audit import Outcome
from app.domain.authorization import Grant, Principal, Role, RoleCatalogue, Scope
from app.domain.client_pseudonym import ClientPseudonyms
from app.domain.closure_service import ClosureInput, ClosureService, GroupOutcome
from app.domain.configuration_document_service import Actor
from app.domain.configuration_package import (
    COUNTED_TABLES,
    PackageSummary,
)
from app.domain.configuration_package import (
    PERMISSION as PLATFORM_MANAGE,
)
from app.domain.default_flows_service import ensure_all_default_flows
from app.domain.entitlements import ClaimMode, resolve
from app.domain.errors import DomainError
from app.domain.evidence import Report, Row, Section, render_json
from app.domain.evidence import render_markdown as render_evidence
from app.domain.identity_provider_service import IdentityProviderService
from app.domain.maintenance import MaintenanceReason, MaintenanceStatus
from app.domain.maintenance_service import MaintenanceService
from app.domain.networks import UNKNOWN_CALLER
from app.domain.platform_settings import EMPTY, PlatformSettingsStore, PortalValues
from app.domain.ports import (
    CertificateProbe,
    Clock,
    IdentityError,
    InstanceProbe,
    IntegrationError,
)
from app.domain.public_address import AddressCheck
from app.domain.retention import candidates_before, summarise
from app.domain.retention_sweep import RetentionSweep
from app.domain.scheduling import Group
from app.domain.services import BookingService
from app.domain.settings_registry import lookup
from app.domain.settings_service import SettingsService
from app.domain.system_log import SystemLog
from app.domain.tls import Address, CertificateCheck
from app.domain.tls_check import TlsWatch
from app.domain.update_policy import upgrade_stop
from app.domain.update_service import UpdateService
from app.domain.updates import OUTCOMES, REPORTED_STEPS, Version
from app.domain.usage_backfill_service import UsageBackfill
from app.domain.webex_connection import video_hosts
from app.i18n import Translator, load_catalogues
from app.keys import client_pseudonym_key, management_token_key
from app.web import navigation
from app.web.authz_report import render_markdown
from app.web.logging_doc import render_markdown as render_logging_doc
from app.web.reporting_doc import render_api_markdown as render_reporting_api_doc
from app.web.reporting_doc import render_markdown as render_reporting_doc
from app.web.settings_doc import render_markdown as render_settings_doc


async def _seed_demo(settings: Settings) -> str:
    """Seed the demo group and return a one-line report."""
    engine = create_engine(settings.database_url)
    try:
        created = await seed_demo(engine)
    finally:
        await engine.dispose()
    state = "created" if created else "already present"
    return f"Demo group {state}: {settings.public_base_url.rstrip('/')}/g/{DEMO_SLUG}\n"


async def _seed_closures(settings: Settings) -> tuple[str, bool]:
    """Seed the demo and its closure examples; report their paths as JSON (ADR 0037).

    It also writes the demonstration of ADR 0121 on ``demo`` (``seed-demonstration``), so the
    e2e stack, which runs this command, carries it (gate item G06). Refused in production: the
    examples include a booking of a made-up participant.
    """
    if settings.environment == "prod":
        return "seed-closures adds a made-up booking; it runs only outside production\n", False
    engine = create_engine(settings.database_url)
    try:
        await seed_demo(engine)
        now = SystemClock().now()
        examples = await seed_closure_examples(engine, now, management_token_key(settings))
        flows = await seed_flow_examples(engine)
        await seed_demonstration_stack(engine, now)
    finally:
        await engine.dispose()
    paths = dataclasses.asdict(examples) | dataclasses.asdict(flows)
    paths["immediate_form"] = IMMEDIATE_FORM  # e2e/requests.ts (G06)
    return json.dumps(paths, indent=2) + "\n", True


async def _seed_demonstration(settings: Settings) -> tuple[str, bool]:
    """Seed the demo and the demonstration fixture on it; report the immediate form (G06).

    Refused in production: the fixture activates flows past the readiness checklist.
    """
    if settings.environment == "prod":
        return "seed-demonstration writes example flows; it runs only outside production\n", False
    engine = create_engine(settings.database_url)
    try:
        await seed_demo(engine)
        await seed_demonstration_stack(engine, SystemClock().now())
    finally:
        await engine.dispose()
    base = settings.public_base_url.rstrip("/")
    return f"Demonstration on {DEMO_SLUG}: {base}{IMMEDIATE_FORM}\n", True


async def _seed_gated_records(settings: Settings) -> tuple[str, bool]:
    """Write one record of each kind only the gated paths write (G07); report their ids.

    Refused in production: the records bypass the rollback gate on purpose, for the upgrade
    matrix's ``rollback`` mode on a throwaway database.
    """
    if settings.environment == "prod":
        return "seed-gated-records bypasses the rollback gate; it runs only outside production\n", (
            False
        )
    engine = create_engine(settings.database_url)
    try:
        await seed_demo(engine)
        records = await write_gated_records(
            engine, SystemClock().now(), management_token_key(settings)
        )
    finally:
        await engine.dispose()
    return json.dumps(dataclasses.asdict(records)) + "\n", True


async def _seed_upgrade_fixture(settings: Settings, bookings: int) -> tuple[str, bool]:
    """Fill the migrated, empty database with the upgrade fixture (ADR 0116 point 7).

    Refused in production: the fixture is made-up data for a throwaway database, and refused
    on a database that already has organisations, so it never mixes with real data.
    """
    if settings.environment == "prod":
        return (
            "seed --upgrade-fixture writes made-up data; it runs only outside production\n",
            False,
        )
    engine = create_engine(settings.database_url)
    try:
        async with SqlUnitOfWork(engine).read() as tx:
            if await tx.list_organisations(Scope(everything=True)):
                return "seed --upgrade-fixture needs an empty database\n", False
        await seed_upgrade_fixture(
            engine,
            SystemClock().now(),
            management_token_key(settings),
            version=settings.app_version,
            commit=settings.app_commit,
            bookings=bookings,
        )
    finally:
        await engine.dispose()
    return f"upgrade fixture written ({bookings} extra bookings)\n", True


UPGRADE_CHECK_AHEAD = timedelta(days=3650)
"""The upgrade check claims jobs as if this far ahead, so every pending job is due."""


def _upgrade_check(
    state: FixtureState, save: Path | None, compare: Path | None
) -> tuple[str, bool]:
    """Report a database's state; save it, and compare it with an earlier one (ADR 0116).

    The state comes from ``inspect_fixture`` at ``now + UPGRADE_CHECK_AHEAD``.
    """
    if save is not None:
        save.write_text(json.dumps(state.to_json(), indent=2) + "\n")
    lines = [f"revision {state.revision}, {state.rows.get('bookings', 0)} bookings"]
    lines += [f"unknown setting {key} (renamed or dropped)" for key in state.settings_unknown]
    findings = (
        compare_states(FixtureState.from_json(json.loads(compare.read_text())), state)
        if compare is not None
        else []
    )
    lines += [f"FAIL {finding}" for finding in findings]
    return "\n".join(lines) + "\n", not findings


@asynccontextmanager
async def _service_app(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[tuple[httpx.AsyncClient, WebexTokens | None]]:
    """Yield an HTTP client and the Service App's tokens (``None`` when not configured)."""
    engine = create_engine(settings.database_url)
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as http:
            integrations = build_integrations(settings, engine, http, SystemClock())
            yield http, integrations.tokens
    finally:
        await engine.dispose()


async def _groups(settings: Settings) -> list[Group]:
    """Return every group (operator commands see all organisations)."""
    engine = create_engine(settings.database_url)
    try:
        async with SqlUnitOfWork(engine).read() as tx:
            return [summary.group for summary in await tx.list_groups(Scope(everything=True))]
    finally:
        await engine.dispose()


@asynccontextmanager
async def _reports(settings: Settings) -> AsyncIterator[ReportStore]:
    """Yield the store of check reports the admin portal shows."""
    engine = create_engine(settings.database_url)
    try:
        yield ReportStore(engine)
    finally:
        await engine.dispose()


NOT_CONFIGURED = (
    "Webex is not configured (WEBEX_CLIENT_ID and WEBEX_WEBHOOK_SECRET); nothing to do.\n"
)


async def _register_webhooks(
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    update_secret: bool = False,
) -> str:
    """Register the webhooks the configured integrations need; return a report.

    With ``update_secret`` the existing Webex webhooks are updated in place with the secret now in
    the environment and the WxCC subscription is renewed, so a rotated installation secret reaches
    the platform without a gap in the events (ADR 0124 point 8; the previous value verifies in the
    meantime).
    """
    targets = webhook_targets(settings)
    if not settings.video_configured or targets.webex_secret is None:
        return NOT_CONFIGURED
    if not targets.https:
        return (
            "WEBHOOK_BASE_URL (or PUBLIC_BASE_URL) must be https: Webex and WxCC only call "
            "public https URLs.\n"
        )
    async with _service_app(settings, transport) as (http, tokens):
        if not can_list_registrations(tokens, targets) or targets.webex_secret is None:
            return NOT_CONFIGURED
        client = AuthorizedClient(http, tokens)
        webex = update_webex_secrets if update_secret else register_webex
        lines = await webex(
            client,
            targets.webex_base_url,
            targets.webex_target,
            targets.webex_secret,
            hosts=video_hosts(await _groups(settings)),
        )
        target, wxcc_base, wxcc_secret = (
            targets.wxcc_target,
            targets.wxcc_base_url,
            targets.wxcc_secret,
        )
        if target and wxcc_base and wxcc_secret:
            if update_secret:
                apply = secret_update(DESCRIPTOR.capabilities.webhook_secret_update)
                outcome = await apply(client, wxcc_base, target, wxcc_secret)
                lines.append(renewal_line(outcome))
            else:
                lines.append(await register_wxcc(client, wxcc_base, target, wxcc_secret))
    return "".join(f"{line}\n" for line in lines)


async def _wxcc_check(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[str, bool]:
    """Probe every Webex and WxCC call; return the report and whether all passed."""
    if not settings.video_configured:
        return (
            "Webex is not configured (WEBEX_CLIENT_ID, WEBEX_CLIENT_SECRET, "
            "WEBEX_REFRESH_TOKEN); nothing to check.\n",
            False,
        )
    async with _service_app(settings, transport) as (http, tokens):
        if tokens is None:  # pragma: no cover - video_configured implies tokens
            return "Webex is not configured; nothing to check.\n", False
        results = await service_app_check(
            http,
            tokens,
            settings.webex_api_base_url,
            settings.wxcc_api_base_url,
            SystemClock(),
            embedded_call_enabled=settings.embedded_call_enabled,
        )
    report = format_report(results)
    if not settings.wxcc_api_base_url:
        report += "WXCC_API_BASE_URL is not set: WxCC was not checked.\n"
    return report, passed(results)


async def _wxcc_config_check(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[str, bool]:
    """Compare WxCC's work item routing with every group's WxCC fields; report and verdict."""
    if not settings.dispatch_configured or not settings.wxcc_api_base_url:
        return (
            "WxCC is not configured (Service App and WXCC_API_BASE_URL); nothing to check.\n",
            False,
        )
    async with _service_app(settings, transport) as (http, tokens):
        groups = [
            GroupRouting(g.slug, *mapping, g.routing_value)
            for g in await _groups(settings)
            if (mapping := channel_and_address(g.contact_center))
        ]
        if not groups:
            return "No group has a WxCC channel and business address; nothing to check.\n", False
        if tokens is None:  # pragma: no cover - dispatch_configured implies tokens
            return "Webex is not configured; nothing to check.\n", False
        try:
            token = await tokens.access_token()
            region, host, org = await region_check(http, token, settings.wxcc_api_base_url)
            results: list[CheckResult] = [region]
            if host and org:
                results += check_groups(groups, await fetch_config(http, token, host, org))
        except IntegrationError as error:
            results = [CheckResult("WxCC configuration", None, False, f"failed: {error.code}")]
    return format_report(results), passed(results)


async def _wxcc_names(
    settings: Settings, channel: str, transport: httpx.AsyncBaseTransport | None
) -> tuple[dict[str, str], tuple[str, str] | None]:
    """Return every queue's id by name and the Work Item channel's (id, name), if WxCC answers.

    Read only (``cjp:config_read``); nothing when WxCC cannot be read, so the flow keeps names.
    """
    if not settings.dispatch_configured or not settings.wxcc_api_base_url:
        return {}, None
    async with _service_app(settings, transport) as (http, tokens):
        if tokens is None:  # pragma: no cover - dispatch_configured implies tokens
            return {}, None
        try:
            token = await tokens.access_token()
            _, host, org = await region_check(http, token, settings.wxcc_api_base_url)
            if not host or not org:
                return {}, None
            config = await fetch_config(http, token, host, org)
        except IntegrationError:
            return {}, None
    found = next((c for c in config.channels if c.name == channel), None)
    return {q.name: q.id for q in config.queues}, (found.id, found.name) if found else None


async def _wxcc_sample_flow(
    settings: Settings,
    slug: str,
    queues: Sequence[str],
    fallback: str | None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[str, bool]:
    """Return the sample flow for ``slug`` and every group sharing its business address.

    One branch per routing value; a value's queue is its ``--queue VALUE=QUEUE`` or, by the
    naming rule, the routing value itself. The default branch goes to ``fallback`` or to the
    first branch's queue. Queue ids come from the organisation's configuration (read only);
    a queue not found there stays a name that is chosen again in Flow Designer.
    """
    groups = await _groups(settings)
    group = next((g for g in groups if g.slug == slug), None)
    if group is None:
        return f"no group '{slug}'\n", False
    mapping = channel_and_address(group.contact_center)
    if mapping is None:
        return f"group '{slug}' has no WxCC channel and business address\n", False
    channel, address = mapping
    chosen: dict[str, str] = {}
    for item in queues:
        value, sep, queue = item.partition("=")
        if not sep or not value or not queue:
            return f"--queue '{item}': use VALUE=QUEUE\n", False
        chosen[value] = queue
    values = [group.routing_value] + sorted(
        {
            g.routing_value
            for g in groups
            if (peer := wxcc_mapping(g.contact_center))
            and peer.business_address == address
            and g.routing_value != group.routing_value
        }
    )
    routes = [Route(value, chosen.get(value, value)) for value in values]
    fallback = fallback or routes[0].queue
    ids, found = await _wxcc_names(settings, channel, transport)
    if found is None:
        sys.stderr.write("channel not found in WxCC: link the flow to it in Flow Designer\n")
    flow = sample_flow(f"openplanner_{group.slug}", routes, fallback, ids, found)
    unknown = sorted(({r.queue for r in routes} | {fallback}) - ids.keys())
    if unknown:
        sys.stderr.write(f"queue not found in WxCC, choose it in Flow Designer: {unknown}\n")
    return json.dumps(flow, indent=2, ensure_ascii=False) + "\n", True


@asynccontextmanager
async def _updates(settings: Settings) -> AsyncIterator[UpdateService]:
    """Yield the update service on the configured database (no release lookups)."""
    engine = create_engine(settings.database_url)
    try:
        async with httpx.AsyncClient(timeout=15.0) as http:
            local = settings.model_copy(update={"update_repository": None})
            yield update_service(local, SqlUnitOfWork(engine), SystemClock(), http)
    finally:
        await engine.dispose()


def _version(settings: Settings) -> str:
    """Return the release and commit this image was built from (ADR 0052)."""
    release = settings.app_version or "none (no release)"
    return f"version {release}\ncommit {settings.app_commit or 'unknown'}\n"


async def _upgrade_path_check(
    settings: Settings, image_version: str | None, stop: str | None
) -> tuple[str, bool]:
    """Say whether this database may migrate to the image (ADR 0116 point 6).

    Defaults are this image's ``APP_VERSION`` and ``MIN_UPGRADE_FROM``; the host updater
    passes the target image's instead, before it switches.
    """
    engine = create_engine(settings.database_url)
    try:
        last = await last_running_version(engine)
    finally:
        await engine.dispose()
    image = Version.parse(settings.app_version if image_version is None else image_version)
    floor = Version.parse(settings.min_upgrade_from if stop is None else stop)
    required = upgrade_stop(image, Version.parse(last) if last else None, floor)
    if required is not None:
        return (
            f"upgrade_path_required: upgrade to {required} first (this database ran {last})\n",
            False,
        )
    return "upgrade path ok\n", True


async def _update_claim(settings: Settings) -> str:
    """Claim the waiting update request; return ``id action target from`` or nothing.

    Every field is validated by the domain (an integer, an action, two versions), so the
    updater can split the line without quoting issues.
    """
    async with _updates(settings) as updates:
        started = await updates.claim()
    if started is None:
        return ""
    return f"{started.id} {started.action} {started.target} {started.from_version}\n"


async def _update_progress(settings: Settings, request_id: int, step: str) -> tuple[str, int]:
    """Record the step a running request has reached; return the stored step and an exit code."""
    steps = {s.value: s for s in REPORTED_STEPS}
    if step not in steps:
        return f"unknown step: {step}\n", 2
    try:
        async with _updates(settings) as updates:
            moved = await updates.report_step(request_id, steps[step])
    except DomainError as error:
        return f"refused: {error}\n", 1
    return f"{moved.step}\n", 0


async def _update_report(
    settings: Settings, request_id: int, status: str, reason: str
) -> tuple[str, int]:
    """Record the outcome of a running request; return the stored status and an exit code."""
    outcomes = {s.value: s for s in OUTCOMES}
    if status not in outcomes:
        return f"unknown status: {status}\n", 2
    try:
        async with _updates(settings) as updates:
            ended = await updates.report(request_id, outcomes[status], reason)
    except DomainError as error:
        return f"refused: {error}\n", 1
    return f"{ended.status}\n", 0


HOST_ACTORS = ("host-cli", "host-updater")
"""Who a maintenance switch from the host is audited as; a fixed list, never free text."""


def _maintenance_line(status: MaintenanceStatus) -> str:
    """Return ``on``/``off`` with the source and the stored details, for scripts and people."""
    state = status.state
    if not status.active:
        return "off\n"
    parts = ["on"]
    if status.environment:
        parts.append("environment")
    if state.on:
        since = state.since.isoformat() if state.since else "?"
        parts += [f"since={since}", f"by={state.by}"]
        if state.reason:
            parts.append(f"reason={state.reason}")
    return " ".join(parts) + "\n"


async def _maintenance(settings: Settings, action: str, reason: str, actor: str) -> str:
    """Switch maintenance on or off, or report it; return the resulting state as one line."""
    engine = create_engine(settings.database_url)
    try:
        uow, clock = SqlUnitOfWork(engine), SystemClock()
        service = MaintenanceService(
            uow,
            clock,
            AdminService(uow, clock),
            environment=settings.maintenance_mode,
            cache=timedelta(0),
        )
        if action == "on":
            await service.switch_on_host(actor, MaintenanceReason(reason))
        elif action == "off":
            await service.switch_off_host(actor)
        return _maintenance_line(await service.stored())
    finally:
        await engine.dispose()


SESSION_REASONS = (EndReason.RESTORE, EndReason.SECRET_ROTATED, EndReason.CLI)
"""Reasons the host may give when it ends all admin sessions; a closed list, never free text."""


async def _sessions_end_all(settings: Settings, reason: EndReason) -> str:
    """End every live admin session (ADR 0098 point 9c); return one line with the count."""
    engine = create_engine(settings.database_url)
    try:
        count = await AdminSessionService(SqlUnitOfWork(engine), SystemClock()).end_all(
            reason, CONFIG_ACTOR
        )
    finally:
        await engine.dispose()
    return f"ended {count} sessions ({reason.value})\n"


async def _usage_backfill(settings: Settings) -> str:
    """Turn the existing booking rows into usage facts (ADR 0117 point 5); one line of counts.

    Safe to run again: a booking already done is not done twice. The worker runs it once by
    itself after the upgrade; this is for a host that wants to see it done or run it again.
    """
    engine = create_engine(settings.database_url)
    try:
        run = await UsageBackfill(
            SqlUnitOfWork(engine), SystemClock(), lambda: settings.reporting_enabled
        ).run()
    finally:
        await engine.dispose()
    if run.skipped:
        return "usage-backfill: reporting is switched off (REPORTING_ENABLED); nothing done\n"
    return f"usage-backfill: {run.bookings} bookings looked at, {run.facts} facts written\n"


async def _ensure_flows(settings: Settings) -> tuple[str, int, bool]:
    """Give every group the legacy pool and flows it lacks (ADR 0121 step 2e).

    Returns the one line to print, the exit code and whether the line goes to stderr.

    Safe to run again: it only adds what is missing. The worker runs it once at start too; this
    is for a host that wants to see it done, for example after a rollback window. An error is one
    line with its type name, never a traceback; exit code 1 also when a group could not be done.
    """
    engine = create_engine(settings.database_url)
    try:
        counts = await ensure_all_default_flows(SqlUnitOfWork(engine))
    except Exception as exc:  # one line with the type, not a traceback (no detail: it may hold PII)
        return f"ensure-flows: failed ({type(exc).__name__})\n", 1, True
    finally:
        await engine.dispose()
    line = (
        f"ensure-flows: {counts.repaired} groups received pool or flow rows,"
        f" {counts.failed} failed"
        + (f" (first error: {counts.first_error})" if counts.failed else "")
        + "\n"
    )
    return line, 1 if counts.failed else 0, False


REKEY_DETAIL = "secrets.rekey"
"""The audit detail of ``rekey``; the counts follow it."""


async def _rekey(settings: Settings) -> tuple[str, int]:
    """Seal every stored secret again under the current key (ADR 0094 point 3).

    Idempotent: values that already carry the current key id are left alone. One system audit
    event with counts only; no key, plaintext or ciphertext reaches the output.
    """
    try:
        box = installation_box(settings)
    except RuntimeError as error:
        return f"{error}\n", 1
    path = database_path(settings.database_url)
    try:
        counts = await asyncio.to_thread(rekey_database, path, box)
    except InvalidTag:
        return (
            "A stored secret opens under no configured key; nothing was changed.\n"
            "Set the previous key as SETTINGS_ENCRYPTION_KEY_PREVIOUS and run it again.\n",
            1,
        )
    engine = create_engine(settings.database_url)
    try:
        clock = SystemClock()
        await AdminService(SqlUnitOfWork(engine), clock).record(
            CONFIG_ACTOR,
            PLATFORM_MANAGE.value,
            Outcome.SUCCESS,
            detail=f"{REKEY_DETAIL},resealed:{counts.resealed},current:{counts.current}",
        )
    finally:
        await engine.dispose()
    return (
        f"resealed {counts.resealed} secrets under the current key; "
        f"{counts.current} were already under it.\n"
        "SETTINGS_ENCRYPTION_KEY_PREVIOUS may be removed now.\n",
        0,
    )


async def _live_settings(settings: Settings, uow: SqlUnitOfWork, clock: Clock) -> LiveSettings:
    """Return the effective settings with the portal values, so the CLI applies the same limits.

    A tool that decides what to purge must read the organisation's maximum (ADR 0102, class D)
    like the worker does; a failed read keeps the environment's values (``LiveSettings``).
    """
    live = LiveSettings(settings, environment(), PlatformSettingsStore(uow), clock)
    await live.refresh()
    return live


async def _purge_overdue(settings: Settings, dry_run: bool = False) -> tuple[str, bool]:
    """Run the retention sweep once and report counts (WP-A1); the second item is success.

    Only counts and group slugs are printed. It fails when a booking could not be purged.
    """
    engine = create_engine(settings.database_url)
    try:
        uow = SqlUnitOfWork(engine)
        clock = SystemClock()
        live = await _live_settings(settings, uow, clock)
        result = await RetentionSweep(uow, clock, live.closure_retention).run(dry_run=dry_run)
        if result.purged:
            await checkpoint_wal(engine)  # WP-A3: no older copy of the data stays in the WAL
    finally:
        await engine.dispose()
    lines = [f"{slug}: {count} overdue\n" for slug, count in sorted(result.per_group.items())]
    if dry_run:
        lines.append(f"{result.overdue} bookings overdue ({result.backlog} for over 48 hours)\n")
    else:
        lines.append(
            f"purged {result.purged} of {result.overdue} overdue bookings "
            f"({result.failed} failed, {result.backlog} were over 48 hours)\n"
        )
    return "".join(lines), result.failed == 0


async def _tls_probe(
    settings: Settings,
    host: str | None = None,
    port: int | None = None,
    probe: CertificateProbe | None = None,
) -> tuple[CertificateCheck, datetime]:
    """Probe the certificate of the public address (stored) or of ``host`` (not stored).

    Returns the check and the time it was made at. The thresholds are the environment's or the
    defaults; the worker applies the portal's.
    """
    engine = create_engine(settings.database_url)
    try:
        uow, clock = SqlUnitOfWork(engine), SystemClock()
        watch = TlsWatch(
            uow,
            clock,
            probe or internal_ca.certificate_probe(settings),
            SystemLog(uow, clock),
            public_base_url=settings.public_base_url,
            interval=timedelta(hours=settings.tls_check_interval_hours),
            warn_within=timedelta(days=settings.tls_expiry_warning_days),
            repeat=timedelta(hours=settings.tls_alert_repeat_hours),
        )
        if host:
            check = await watch.probe(Address(host, port or 443))
        else:
            check = await watch.check()
        return check, clock.now()
    finally:
        await engine.dispose()


def _probe_trusting(ca_file: str | None) -> InstanceProbe | None:
    """Return a probe that trusts only the CA bundle in ``ca_file``, or ``None`` for the default.

    For a proxy whose certificate comes from an internal or test CA (``scripts/check-proxy.sh``);
    the default probe uses the host's CA bundle like a participant's browser.
    """
    if ca_file is None:
        return None
    context = ssl.create_default_context(cafile=ca_file)
    return HttpxInstanceProbe(transport=httpx.AsyncHTTPTransport(verify=context))


async def _tls_check(
    settings: Settings,
    host: str | None = None,
    port: int | None = None,
    probe: CertificateProbe | None = None,
) -> tuple[str, bool]:
    """Run ``tls-check``; return the report and whether the finding is ``ok``."""
    check, now = await _tls_probe(settings, host, port, probe)
    return _tls_lines(check, now), check.ok


async def _address_checks(
    settings: Settings, probe: InstanceProbe | None = None
) -> list[AddressCheck] | None:
    """Run the round trip to the public address (and the webhook address) and store it.

    Returns ``None`` when the probe is switched off (``PUBLIC_ADDRESS_CHECK_ENABLED``).
    """
    if not settings.public_address_check_enabled:
        return None
    engine = create_engine(settings.database_url)
    try:
        uow, clock = SqlUnitOfWork(engine), SystemClock()
        watch = AddressWatch(
            uow,
            clock,
            probe or internal_ca.instance_probe(settings),
            SystemLog(uow, clock),
            public_base_url=settings.public_base_url,
            webhook_base_url=settings.webhook_base_url,
            interval=timedelta(hours=settings.tls_check_interval_hours),
            repeat=timedelta(hours=settings.tls_alert_repeat_hours),
        )
        return await watch.check()
    finally:
        await engine.dispose()


async def _address_check(
    settings: Settings, probe: InstanceProbe | None = None
) -> tuple[str, bool]:
    """Run ``address-check``; return the report and whether every address is ``ok``.

    A switched-off probe is reported as such and counts as a pass for the exit code.
    """
    checks = await _address_checks(settings, probe)
    if checks is None:
        return "not checked: PUBLIC_ADDRESS_CHECK_ENABLED is false on this server\n", True
    lines = "".join(
        f"{c.kind.value:<9}{c.url}  {c.finding.value}"
        f"{f' ({c.error})' if c.error else ''}"
        f"{f'  scheme={c.scheme}' if c.scheme else ''}"
        f"{f'  forwarded={c.forwarded.value}' if c.forwarded else ''}\n"
        for c in checks
    )
    return lines, all(c.ok for c in checks)


def _tls_lines(check: CertificateCheck, now: datetime) -> str:
    """Write a check as ``name  value`` lines."""
    certificate = check.certificate
    rows = [
        ("host", check.host),
        ("finding", check.finding.value),
        ("trust", check.trust.value if check.trust else "-"),
        ("error", check.error or "-"),
    ]
    if certificate is not None:
        rows += [
            ("subject", certificate.subject),
            ("issuer", certificate.issuer),
            ("names", ", ".join(certificate.names) or "-"),
            ("valid from", certificate.not_before.isoformat()),
            (
                "valid until",
                f"{certificate.not_after.isoformat()} ({certificate.days_left(now)} days)",
            ),
        ]
    return "".join(f"{name:<12}{value}\n" for name, value in rows)


def _backup_dir(settings: Settings) -> tuple[Path, Path]:
    """Return the database file and its backup directory (``data/backups``)."""
    database = database_path(settings.database_url)
    return database, database.parent / "backups"


def _backup(settings: Settings, name: str | None, *, prune: bool) -> str:
    """Back up the database as ``name`` (if given) and delete expired backups (if asked)."""
    database, directory = _backup_dir(settings)
    lines = []
    if name is not None:
        backup_database(database, directory, name)
        lines.append(f"backup written: {name}\n")
    if prune:
        lines.append(f"old backups deleted: {prune_backups(directory, datetime.now(UTC))}\n")
    return "".join(lines)


def _restore(settings: Settings, name: str) -> str:
    """Put backup ``name`` back; the web and worker containers must be stopped."""
    database, directory = _backup_dir(settings)
    restore_database(database, directory, name)
    return f"restored {name}\n"


async def _listing(
    settings: Settings, client: AuthorizedClient, targets: WebhookTargets
) -> Listing:
    """List and classify every registration and store the result for the admin portal."""
    async with _reports(settings) as reports:
        return await check_registrations(
            client,
            targets,
            video_hosts(await _groups(settings)),
            reports,
            SystemClock().now(),
        )


async def _webhooks_list(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[str, bool]:
    """List every registration; the verdict is whether all are current and none is missing."""
    targets = webhook_targets(settings)
    if not settings.video_configured:
        return NOT_CONFIGURED, False
    async with _service_app(settings, transport) as (http, tokens):
        if not can_list_registrations(tokens, targets):
            return NOT_CONFIGURED, False
        listing = await _listing(settings, AuthorizedClient(http, tokens), targets)
    header = f"Compared with WEBHOOK_BASE_URL {targets.base}\n"
    ok = listing.in_order
    return header + format_listing(listing), ok


async def _webhooks_reset(
    settings: Settings,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    confirmed: bool,
    reregister: bool = False,
) -> tuple[str, bool]:
    """Delete stale registrations (a dry run unless ``confirmed``), then maybe register anew.

    Foreign and current registrations are never deleted. The verdict is whether nothing was
    refused or failed.
    """
    targets = webhook_targets(settings)
    if not settings.video_configured:
        return NOT_CONFIGURED, False
    async with _service_app(settings, transport) as (http, tokens):
        if not can_list_registrations(tokens, targets):
            return NOT_CONFIGURED, False
        client = AuthorizedClient(http, tokens)
        listing = await _listing(settings, client, targets)
        lines = [f"{len(listing.stale)} stale registration(s)."]
        lines += [f"{e.platform} listing: refused ({e.code})" for e in listing.errors]
        lines += await delete_stale(
            client,
            targets.webex_base_url,
            targets.wxcc_base_url,
            listing,
            confirmed=confirmed,
        )
        if confirmed:
            await _listing(settings, client, targets)
    ok = not any(": refused" in line or ": failed" in line for line in lines)
    if not confirmed:
        lines.append("Dry run: nothing deleted. Run again with --yes to delete.")
        if reregister:
            lines.append("--reregister runs register-webhooks only together with --yes.")
    report = "".join(f"{line}\n" for line in lines)
    if confirmed and reregister:
        registered = await _register_webhooks(settings, transport)
        ok = ok and ": refused" not in registered
        report += registered
    return report, ok


async def _organisation_webhooks_reset(
    settings: Settings,
    slug: str,
    transport: httpx.AsyncBaseTransport | None = None,
    *,
    confirmed: bool,
) -> tuple[str, bool]:
    """Delete one organisation's stale registrations at its own addresses (ADR 0131 point 8).

    A dry run unless ``confirmed``. The adapter classifies only what is at the organisation's own
    addresses as its own (``Expected.own``), so the installation's registrations and every other
    organisation's stay as they are, also when they share one Webex organisation. The verdict is
    whether nothing was refused or failed.
    """
    engine = create_engine(settings.database_url)
    try:
        async with httpx.AsyncClient(timeout=15.0, transport=transport) as http:
            wired = build_integrations(settings, engine, http, SystemClock())
            async with SqlUnitOfWork(engine).read() as tx:
                organisation = await tx.get_organisation(slug)
                groups = (
                    await tx.list_groups(Scope(organisations=frozenset({slug})))
                    if organisation
                    else []
                )
            if organisation is None:
                return f"No organisation {slug}.\n", False
            if wired.webex_webhooks is None:
                return (
                    "No settings key: no organisation has a Webex connection; nothing to do.\n",
                    False,
                )
            lines = await wired.webex_webhooks.reset(
                organisation.id,
                slug,
                video_hosts(summary.group for summary in groups),
                SystemClock().now(),
                confirmed=confirmed,
            )
    finally:
        await engine.dispose()
    if lines is None:
        return f"{slug} has no complete Webex connection or webhook secret; nothing to do.\n", False
    ok = not any(": refused" in line or ": failed" in line for line in lines)
    if not confirmed:
        lines.append("Dry run: nothing deleted. Run again with --yes to delete.")
    return "".join(f"{line}\n" for line in lines), ok


async def _webhooks_health(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[str, bool]:
    """Report token health and send signed test events through ``WEBHOOK_BASE_URL``."""
    targets = webhook_targets(settings)
    base = targets.base
    results: list[CheckResult] = []
    if not targets.https:
        results.append(
            CheckResult("WEBHOOK_BASE_URL", None, False, "not https: Webex and WxCC cannot deliver")
        )
    clock = SystemClock()
    async with _service_app(settings, transport) as (http, tokens):
        if tokens is not None:
            results += await run_checks(http, tokens, [], clock)
            results += _token_expiry(await tokens.health())
        async with _reports(settings) as reports:
            deliveries = await run_delivery_test(http, targets, reports, clock.now())
    results += delivery_checks(deliveries)
    if not deliveries:
        results.append(
            CheckResult("delivery self-test", None, False, "no webhook secret is configured")
        )
    return f"Delivery through {base}\n" + format_report(results), passed(results)


def _token_expiry(health: TokenHealth) -> list[CheckResult]:
    """Return when the access and refresh tokens expire (``WARN`` within 14 days)."""
    if health.access_expires_at is None or health.refresh_expires_at is None:
        return []
    refresh = health.refresh_expires_at.strftime("%Y-%m-%d %H:%M UTC")
    return [
        CheckResult(
            "access token",
            None,
            True,
            f"expires {health.access_expires_at.strftime('%Y-%m-%d %H:%M UTC')}",
        ),
        CheckResult(
            "refresh token",
            None,
            not health.refresh_expiring_soon,
            f"expires {refresh}"
            + (": generate new tokens soon (runbook)" if health.refresh_expiring_soon else ""),
            required=False,
        ),
    ]


# --- when nobody can log in (ADR 0042 §8, §10) ------------------------------------------------

CLI_ACTOR = Principal(
    subject="system:cli",
    display_name="host CLI",
    grants=frozenset({Grant(Role.SUPERUSER.value)}),
)
"""Who the host commands act as: access to the host is the authorisation (ADR 0042 §10).

Used only inside this process to call the same domain services as the portal, so their
rules and audit apply unchanged; it never becomes a session, a user or a role grant.
"""

CLAIM_SETTINGS = (
    "oidc_role_claim",
    "oidc_organisation_claim",
    "oidc_group_claim",
    "oidc_role_superuser",
    "oidc_role_org_admin",
    "oidc_role_group_admin",
    "oidc_role_auditor",
    "oidc_role_agent",
    "oidc_entitlement_claim",
    "oidc_entitlement_prefix",
    "oidc_claim_mode",
)
"""The claim mapping ``oidc-check`` prints: claim names, role values and the mode, never secrets."""


def _oidc_target(settings: Settings) -> OidcTarget | None:
    """Return what the login is compared with; ``None`` when no discovery URL is set."""
    if settings.oidc_discovery_url is None:
        return None
    return OidcTarget(
        discovery_url=settings.oidc_discovery_url,
        redirect_uri=f"{settings.public_base_url.rstrip('/')}/admin/callback",
        require_https=settings.environment == "prod",
        client_secret_set=settings.oidc_client_secret is not None,
        expected_issuer=settings.oidc_issuer,
    )


async def _oidc_inspection(
    target: OidcTarget, transport: httpx.AsyncBaseTransport | None = None
) -> OidcInspection:
    """Run ``oidc-check``: two reads only (discovery and key set), no login, no secret."""
    async with httpx.AsyncClient(timeout=15.0, transport=transport) as http:
        return await inspect_oidc(http, target)


async def _oidc_check(
    settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> tuple[str, bool]:
    """Check the login configuration against the provider; print the effective claim mapping.

    Two reads only (discovery and key set): no login is started and no secret is printed.
    """
    target = _oidc_target(settings)
    if target is None:
        return "OIDC_DISCOVERY_URL is not set: the admin portal is disabled.\n", False
    results = (await _oidc_inspection(target, transport)).results
    width = max(len(name) for name in CLAIM_SETTINGS) + 1
    mapping = "".join(
        f"  {name.upper():<{width}}{getattr(settings, name)}  "
        f"{'env' if name in settings.model_fields_set else 'default'}\n"
        for name in CLAIM_SETTINGS
    )
    return format_report(results) + "\nClaim mapping (value, source):\n" + mapping, passed(results)


async def _idp_check(
    settings: Settings,
    key: str,
    transport: httpx.AsyncBaseTransport | None = None,
    resolve: Resolver = system_resolver,
) -> tuple[str, bool]:
    """Check one organisation provider without a login (ADR 0083 point 19).

    The outbound guard on its discovery address, then the same two reads as ``oidc-check``
    against the issuer pinned at registration, and the client authentication method. Prints
    the provider's switch and its domains with their state; never a secret or a key.
    """
    engine = create_engine(settings.database_url)
    try:
        uow = SqlUnitOfWork(engine, secret_box(settings))
        async with uow.read() as tx:
            provider = await tx.get_identity_provider(key)
            keys = await tx.get_signing_keys(key) if provider is not None else []
            domains = (
                await tx.list_login_domains(Scope(everything=True), key)
                if provider is not None
                else []
            )
    finally:
        await engine.dispose()
    if provider is None:
        return f"no identity provider with key {key!r}\n", False
    lab = settings.environment != "prod"
    async with httpx.AsyncClient(timeout=15.0, transport=transport) as http:
        try:
            await guarded_request(
                http, "GET", provider.discovery_url, resolve=resolve, allow_private=lab
            )
            guard = CheckResult("outbound guard", None, True, "discovery address allowed")
        except OutboundRefusedError as refused:
            guard = CheckResult("outbound guard", None, False, f"refused: {refused.reason}")
        except httpx.HTTPError as exc:
            guard = CheckResult("outbound guard", None, False, f"no answer: {type(exc).__name__}")
    credential = (
        any(k.retired_at is None for k in keys) if provider.needs_key else provider.secret_set
    )
    target = OidcTarget(
        discovery_url=provider.discovery_url,
        redirect_uri=f"{settings.public_base_url.rstrip('/')}/admin/callback",
        require_https=not lab,
        client_secret_set=credential,
        expected_issuer=provider.issuer,
    )
    results = [guard, *(await _oidc_inspection(target, transport)).results]
    state = "on" if provider.enabled else "off"
    lines = [
        f"\nProvider {provider.key} of organisation {provider.organisation}: {state}, "
        f"client authentication {provider.client_auth.value}\n",
        "Domains:\n",
        *(f"  {d.domain}  {d.state.value}\n" for d in domains),
    ]
    if not domains:
        lines.append("  none: no login goes to this provider\n")
    return format_report(results) + "".join(lines), passed(results)


async def _idp_disable(settings: Settings, key: str) -> tuple[str, bool]:
    """Switch one organisation provider off from the host (ADR 0083 point 19).

    For when the portal cannot be reached. Audited as ``system:cli`` like the portal's switch;
    the provider's sessions end at their next request. Nothing is added or deleted.
    """
    engine = create_engine(settings.database_url)
    try:
        uow = SqlUnitOfWork(engine, secret_box(settings))
        clock = SystemClock()
        async with uow.read() as tx:
            provider = await tx.get_identity_provider(key)
        if provider is None:
            return f"no identity provider with key {key!r}\n", False
        service = IdentityProviderService(
            uow,
            clock,
            AdminService(uow, clock),
            None,
            EcSigningKeys(),
            limit=lambda: settings.idp_max_per_organisation,
            platform_discovery_url=lambda: settings.oidc_discovery_url,
        )
        changed = await service.set_enabled(CLI_ACTOR, provider.organisation, key, False)
    finally:
        await engine.dispose()
    return (f"switched off {key}\n" if changed else f"{key} was already off\n"), True


def _read_claims(path: Path) -> object:
    """Return the sample claims of ``path`` as data, or the reason it is unusable."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        return f"cannot read {path}: {type(exc).__name__}"


async def _oidc_claims(settings: Settings, sample: object) -> tuple[str, bool]:
    """Resolve ``sample`` claims without a login (ADR 0049 point 16).

    Prints the mode, every grant and every refused value with its reason, so the IdP team can
    test an attribute contract before anyone logs in. Reads the directory from the database;
    the sample is data and is never logged.
    """
    if isinstance(sample, str):
        return f"{sample}\n", False
    if not isinstance(sample, dict) or "sub" not in sample:
        return 'the claims file must be a JSON object with at least "sub"\n', False
    mapping = claim_mapping(settings.login_values, settings.oidc_entitlements_max_values)
    try:
        claims = login_claims(sample, mapping, log_lockout=False)
    except IdentityError as exc:
        return f"refused: {exc.code}\n", False
    engine = create_engine(settings.database_url)
    try:
        uow = SqlUnitOfWork(engine, secret_box(settings))
        async with uow.read() as tx:
            directory = await tx.get_directory()
            catalogue = RoleCatalogue(tuple(await tx.get_custom_roles()))
    finally:
        await engine.dispose()
    mode = ClaimMode(settings.oidc_claim_mode)
    outcome = resolve(claims, mode, settings.oidc_entitlement_prefix, directory, catalogue)
    lines = [f"mode: {mode.value}", f"subject: {claims.subject}"]
    if outcome.ambiguous:
        lines.append("refused: ambiguous_claims (two roles of one reach over several targets)")
    lines += [f"grant: {g.key}" for g in sorted(outcome.principal.grants, key=lambda g: g.key)]
    lines += [f"refused value: {r.value} ({r.reason.value})" for r in outcome.refused]
    if outcome.mismatch:
        lines.append(f"shadow mismatch: {outcome.mismatch}")
    if not outcome.principal.grants:
        lines.append("no grant: this login would hold no role")
    return "\n".join(lines) + "\n", bool(outcome.principal.grants) and not outcome.ambiguous


@asynccontextmanager
async def _closures(settings: Settings) -> AsyncIterator[ClosureService]:
    """Yield the closure service wired as in the web process (same rules, mails, audit)."""
    engine = create_engine(settings.database_url)
    try:
        uow = SqlUnitOfWork(engine, secret_box(settings))
        clock = SystemClock()
        live = await _live_settings(settings, uow, clock)
        bookings = BookingService(
            uow,
            clock,
            management_token_key(settings),
            closure_retention=live.closure_retention,
            treatment_buffer=lambda org: live.for_organisation(org).treatment_buffer_minutes,
        )
        yield ClosureService(uow, clock, AdminService(uow, clock), bookings, live.closure_retention)
    finally:
        await engine.dispose()


def _group_lines(verb: str, outcomes: list[GroupOutcome], suffix: str) -> str:
    """Return one line per group of an organisation-wide closure or lift."""
    return "".join(
        f"{verb} {o.slug}{suffix.format(o.bookings)}\n"
        if o.changed
        else f"skipped {o.slug}: {'already closed' if verb == 'closed' else 'not closed'}\n"
        for o in outcomes
    )


async def _closure_start(
    settings: Settings,
    *,
    group: str | None,
    organisation: str | None,
    notices: dict[str, str],
    ends_at: datetime | None,
) -> tuple[str, bool]:
    """Close a group or every group of an organisation now (ADR 0024) for an IdP outage."""
    closure = ClosureInput(starts_at=None, ends_at=ends_at, notices=notices)
    suffix = ": {} bookings on hold"
    try:
        async with _closures(settings) as service:
            if group is not None:
                count = await service.close_group(CLI_ACTOR, group, closure)
                return f"closed {group}{suffix.format(count)}\n", True
            # argparse requires one of the two; an empty slug is refused as not permitted.
            outcomes = await service.close_organisation(CLI_ACTOR, organisation or "", closure)
    except DomainError as error:
        return f"refused: {error.code}\n", False
    return _group_lines("closed", outcomes, suffix) or "no groups\n", True


async def _closure_lift(
    settings: Settings, *, group: str | None, organisation: str | None
) -> tuple[str, bool]:
    """End a closure now; bookings on hold stay on hold until an admin handles them."""
    try:
        async with _closures(settings) as service:
            if group is not None:
                await service.lift(CLI_ACTOR, group, reinstate=False)
                return f"lifted {group}\n", True
            outcomes = await service.lift_organisation(
                CLI_ACTOR, organisation or "", reinstate=False
            )
    except DomainError as error:
        return f"refused: {error.code}\n", False
    return _group_lines("lifted", outcomes, "") or "no groups\n", True


def _moment(value: str) -> datetime:
    """Parse ``--end``: ISO 8601 with an offset, so the moment is never ambiguous."""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("use ISO 8601, e.g. 2026-11-02T08:00+01:00") from exc
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("include the offset, e.g. 2026-11-02T08:00+01:00")
    return parsed.astimezone(UTC)


CONFIG_ACTOR = "system:cli"
"""The audit actor of the host's configuration commands (ADR 0042 §10, ADR 0089 point 6)."""


def _config_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """Add ``config export|plan|apply|import|show|env``: the configuration on the host.

    ``export``, ``plan`` and ``apply`` work on the JSON document (ADR 0099); ``import``,
    ``show`` and ``env`` still read a SQLite package (ADR 0089) for one release.
    """
    config_cmd = commands.add_parser(
        "config", help="export, plan and apply the configuration as a JSON document (ADR 0099)"
    )
    actions = config_cmd.add_subparsers(dest="action", required=True)
    export_cmd = actions.add_parser("export", help="write the configuration as a document")
    export_cmd.add_argument("path", type=Path, help="the document file to write (mode 600)")
    show_cmd = actions.add_parser("show", help="what a SQLite package holds")
    show_cmd.add_argument("path", type=Path, help="the package file")
    import_cmd = actions.add_parser(
        "import", help="apply a SQLite package as a replacing document (read for one release)"
    )
    import_cmd.add_argument("path", type=Path, help="the package file")
    plan_cmd = actions.add_parser("plan", help="what a configuration document would change")
    apply_cmd = actions.add_parser("apply", help="apply a configuration document (ADR 0099)")
    add_document_arguments(export_cmd, plan_cmd, apply_cmd)
    env_cmd = actions.add_parser("env", help="write the package's login variables as an env file")
    env_cmd.add_argument("path", type=Path, help="the package file")
    env_cmd.add_argument(
        "--out",
        type=Path,
        required=True,
        help="the env file to write (600), or - for standard output (the installer's one-off "
        "container, whose filesystem is read-only; ADR 0089 point 8)",
    )
    for sub in (show_cmd, import_cmd, env_cmd):
        sub.add_argument(
            "--passphrase-file",
            type=Path,
            required=True,
            metavar="PATH",
            help="a file whose first line is the passphrase (never on the command line)",
        )


def _summary_lines(summary: PackageSummary) -> str:
    """Return a package summary as the ``show`` and ``import`` commands print it."""
    rows = [
        ("exported", summary.created_at.isoformat()),
        ("from", summary.installation or "(no installation name)"),
        ("version", summary.app_version or "(development)"),
        ("revision", summary.revision),
        *((name, str(summary.counts.get(name, 0))) for name in COUNTED_TABLES),
        ("secrets", str(summary.secrets)),
        ("environment", ", ".join(summary.environment) or "(none)"),
    ]
    return "".join(f"{name:<20}{value}\n" for name, value in rows)


async def _config(settings: Settings, args: argparse.Namespace) -> tuple[str, int]:
    """Run a ``config`` command; return the report and exit code. Never prints a secret."""
    if args.action in ("export", "plan", "apply"):
        return await run_document(settings, args)
    passphrase = _passphrase(args.passphrase_file) or ""
    async with httpx.AsyncClient(timeout=10.0) as http:
        service, engine, transfer = package_service(settings, http)
        try:
            package = await asyncio.to_thread(Path(args.path).read_bytes)
            if args.action == "show":
                return _summary_lines(await service.inspect(package, passphrase)), 0
            if args.action == "env":
                values = environment_values(package, passphrase, transfer.work_dir)
                lines = "".join(f"{key}={value}\n" for key, value in values.items())
                if str(args.out) == "-":
                    return lines, 0
                _write_private(args.out, lines.encode())
                return f"env file written: {args.out} ({len(values)} variables)\n", 0
            summary = await service.import_(Actor.host(), package, passphrase)
            return "configuration imported\n" + _summary_lines(summary), 0
        except DomainError as error:
            return f"Refused ({error.code.value}).\n", 2
        finally:
            await engine.dispose()


def _closure_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """Add ``closure start`` and ``closure lift``, each for one group or one organisation."""
    closure = commands.add_parser("closure", help="emergency closure while nobody can log in")
    actions = closure.add_subparsers(dest="closure_action", required=True)
    start = actions.add_parser("start", help="close now")
    lift = actions.add_parser("lift", help="end the closure now")
    for action in (start, lift):
        target = action.add_mutually_exclusive_group(required=True)
        target.add_argument("--group", metavar="SLUG")
        target.add_argument("--organisation", metavar="SLUG")
    start.add_argument("--notice-nl", required=True, metavar="TEXT")
    start.add_argument("--notice-en", required=True, metavar="TEXT")
    start.add_argument("--end", type=_moment, metavar="ISO", help="default: until lifted")


def _closure(settings: Settings, args: argparse.Namespace) -> int:
    """Run ``closure start`` or ``closure lift``."""
    if args.closure_action == "start":
        notices = {"nl": args.notice_nl, "en": args.notice_en}
        outcome = _closure_start(
            settings,
            group=args.group,
            organisation=args.organisation,
            notices=notices,
            ends_at=args.end,
        )
    else:
        outcome = _closure_lift(settings, group=args.group, organisation=args.organisation)
    return _write(asyncio.run(outcome))


def _init(out: Path) -> tuple[str, bool]:
    """Generate the bootstrap keys into ``out``; list what the operator still sets (§9).

    Needs no settings: it runs before the environment is complete. Never prints a key.
    """
    try:
        write_secrets(out)
    except InitRefusedError:
        return (
            f"{out} exists; nothing written. A new SETTINGS_ENCRYPTION_KEY would make every "
            "secret stored in the database unreadable.\n",
            False,
        )
    width = max(len(spec.env) for spec in remaining_variables()) + 2
    todo = "".join(f"  {spec.env:<{width}}{spec.description}\n" for spec in remaining_variables())
    return (
        f"Wrote {out} (mode 0600): SETTINGS_ENCRYPTION_KEY, MANAGEMENT_TOKEN_KEY, "
        "SESSION_SECRET.\n"
        "Keep a copy of this file apart from the database backup.\n\n"
        "Still to set in .env or the secret store (class A and B; docs/settings.md):\n" + todo,
        True,
    )


def _settings(settings: Settings, action: str, key: str | None) -> tuple[str, int]:
    """Run ``settings list`` or ``settings show KEY``; return the report and exit code.

    The portal values come from the database; when it cannot be read, the report says so
    and shows the environment and the defaults only.
    """
    spec = lookup(key or "") if action != "list" else None
    if action != "list" and spec is None:
        return "Unknown setting; `settings list` shows every variable.\n", 2
    portal, note = asyncio.run(_portal_values(settings))
    states = describe(settings, environment(), portal)
    if spec is None:
        return note + format_list(states), 0
    return note + format_one(next(s for s in states if s.spec is spec)), 0


async def _change_setting(settings: Settings, args: argparse.Namespace) -> tuple[str, int]:
    """Run ``settings set`` or ``settings reset``; audited as ``system:cli`` (ADR 0042 §10).

    Refusals name the code and the variable, never the submitted value. The processes pick
    the change up within 10 seconds (web) or one loop (worker).
    """
    spec = lookup(args.key or "") if args.key else None
    if args.key and spec is None:
        return "Unknown setting; `settings list` shows every variable.\n", 2
    environ = environment()
    engine = create_engine(settings.database_url)
    uow = SqlUnitOfWork(engine)
    clock = SystemClock()
    service = SettingsService(
        uow,
        clock,
        AdminService(uow, clock),
        locked=lambda: locked_keys(environ),
        combination=lambda proposed: combination_problem(settings, environ, proposed),
    )
    try:
        if args.action == "set" and spec is not None:
            await service.change_host(spec.key, args.value, hours=args.hours)
            return f"{spec.env} set to {args.value.strip()}.\n", 0
        if spec is not None:
            removed = await service.reset_host(spec.key)
            return f"{spec.env} reset.\n" if removed else f"{spec.env} had no portal value.\n", 0
        return f"{await service.reset_all_host()} portal values removed.\n", 0
    except DomainError as error:
        name = spec.env if spec else "setting"
        return f"Refused ({error.code.value}): {name}.\n", 2
    finally:
        await engine.dispose()


async def _portal_values(settings: Settings) -> tuple[PortalValues, str]:
    """Read the stored portal values; on failure return none and a note naming the error type."""
    engine = create_engine(settings.database_url)
    store = PlatformSettingsStore(SqlUnitOfWork(engine))
    try:
        await store.refresh()
    except Exception as exc:  # no database, or not migrated: the environment still tells a lot
        return EMPTY, f"Portal values not read ({type(exc).__name__}); showing env and defaults.\n"
    finally:
        await engine.dispose()
    return store.current, ""


async def _guarded(key: str, title: str, make: Callable[[], Awaitable[Section]]) -> Section:
    """Run one collector of the evidence report; a failure becomes a failed section.

    Only the exception's class name is kept, never its message, which could carry an address
    or a value. One broken collector therefore never costs the rest of the report.
    """
    try:
        return await make()
    except Exception as exc:  # any collector may fail on its own: the report says which
        return collector_failed(key, title, exc)


async def _evidence(
    settings: Settings,
    *,
    oidc_transport: httpx.AsyncBaseTransport | None = None,
    tls_probe: CertificateProbe | None = None,
    address_probe: InstanceProbe | None = None,
) -> Report:
    """Collect the evidence report (WP-C2) from the checks and readers that already exist.

    ``oidc-check``, ``tls-check`` and ``address-check`` run as they do on their own, so they
    store their result for System status like them. Nothing here measures anything itself.
    """
    clock = SystemClock()
    now = clock.now()
    portal, note = await _portal_values(settings)
    environ = environment()
    live = effective(settings, environ, portal, now)
    engine = create_engine(settings.database_url)
    uow = SqlUnitOfWork(engine)
    everything = Scope(everything=True)

    async def oidc() -> Section:
        target = _oidc_target(settings)
        inspection = await _oidc_inspection(target, oidc_transport) if target else None
        return oidc_section(inspection, settings, target.issuer if target else None)

    async def address() -> Section:
        return address_section(await _address_checks(settings, address_probe))

    async def tls() -> Section:
        check, made_at = await _tls_probe(settings, probe=tls_probe)
        return tls_section(check, made_at)

    async def hosts() -> Section:
        async with uow.read() as tx:
            organisations = await tx.list_organisations(everything)
            channels = [
                (organisation.slug, found)
                for organisation in organisations
                for found in await tx.get_channel_settings(organisation.id)
            ]
            slugs = {organisation.slug for organisation in organisations}
            providers = [
                (provider.organisation, provider.discovery_url)
                for provider in await tx.list_identity_providers(everything)
                if provider.organisation in slugs
            ]
            destinations = await tx.list_log_destinations(everything)
        return hosts_section(live, destinations, providers, channels)

    async def logs() -> Section:
        async with uow.read() as tx:
            destinations = await tx.list_log_destinations(everything)
            status = await tx.list_log_destination_status(everything)
        return logs_section(live, destinations, status)

    async def retention() -> Section:
        retention_of = (await _live_settings(settings, uow, clock)).closure_retention
        async with uow.read() as tx:
            facts = await tx.list_retention(everything, candidates_before(now))
        return retention_section(summarise(facts, now, retention_of))

    async def rotation() -> Section:
        return rotation_section(await rotation_status(engine, settings, now))

    async def overview() -> Section:
        section = settings_section(describe(settings, environ, portal, now))
        if not note:
            return section
        return dataclasses.replace(
            section, rows=(Row("portal values", note.strip()), *section.rows)
        )

    try:
        sections = [
            version_section(settings),
            await _guarded("oidc", "Identity provider (oidc-check)", oidc),
            await _guarded("address", "Public address (address-check)", address),
            await _guarded("tls", "Certificate (tls-check)", tls),
            await _guarded("hosts", "Configured external hosts", hosts),
            await _guarded("logs", "Log destinations", logs),
            await _guarded("retention", "Retention", retention),
            await _guarded("rotation", "Key rotation", rotation),
            await _guarded("settings", "Settings (class, source, value)", overview),
        ]
    finally:
        await engine.dispose()
    return Report(now, tuple(sections))


def _evidence_command(settings: Settings, args: argparse.Namespace) -> int:
    """Run ``evidence``: print one format, or with ``--out`` write both files (mode 600)."""
    report = asyncio.run(_evidence(settings))
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        _write_private(args.out / "evidence.md", render_evidence(report).encode())
        _write_private(args.out / "evidence.json", render_json(report).encode())
        sys.stdout.write(f"written {args.out / 'evidence.md'} and {args.out / 'evidence.json'}\n")
    else:
        sys.stdout.write(render_json(report) if args.format == "json" else render_evidence(report))
    return 0 if report.ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Parse the command line and run the chosen command; return the exit code."""
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("seed-demo", help="create the demo organisations and groups")
    commands.add_parser("seed-closures", help="add the closure examples (not in production)")
    commands.add_parser(
        "seed-demonstration", help="add the demonstration flows to demo (not in production)"
    )
    commands.add_parser(
        "seed-gated-records", help="write the records the rollback gate holds back (not in prod)"
    )
    path_cmd = commands.add_parser(
        "upgrade-path-check", help="refuse a database older than MIN_UPGRADE_FROM (ADR 0116)"
    )
    path_cmd.add_argument("--image-version", help="the image to migrate to (default: this one)")
    path_cmd.add_argument("--stop", help="its MIN_UPGRADE_FROM (default: this image's)")
    seed_cmd = commands.add_parser("seed", help="generated data sets (not in production)")
    seed_cmd.add_argument(
        "--upgrade-fixture", action="store_true", required=True, help="the upgrade fixture"
    )
    seed_cmd.add_argument(
        "--bookings", type=int, default=0, help="extra generated bookings (duration budget)"
    )
    check_cmd = commands.add_parser("upgrade-check", help="state of a database for the matrix")
    check_cmd.add_argument("--save", type=Path, help="write the state as JSON")
    check_cmd.add_argument("--compare", type=Path, help="an earlier state; exit 1 on a finding")
    commands.add_parser("authz-matrix", help="print the authorisation matrix as Markdown")
    commands.add_parser("admin-map", help="print the admin structure as Markdown")
    register_cmd = commands.add_parser(
        "register-webhooks", help="register Webex webhooks and WxCC subscription"
    )
    register_cmd.add_argument(
        "--update-secret",
        action="store_true",
        help="after rotating WEBEX_WEBHOOK_SECRET or WXCC_WEBHOOK_SECRET: give the existing "
        "webhooks and subscription the new secret (ADR 0124 point 8)",
    )
    commands.add_parser("wxcc-check", help="probe the Webex and WxCC calls (status, scope hints)")
    commands.add_parser("wxcc-config-check", help="check WxCC's routing configuration per group")
    sample_cmd = commands.add_parser(
        "wxcc-sample-flow", help="print an importable Flow Designer flow for a group's work items"
    )
    sample_cmd.add_argument("--group", required=True, help="the group's web address (slug)")
    sample_cmd.add_argument(
        "--queue", action="append", default=[], help="VALUE=QUEUE: the queue of a routing value"
    )
    sample_cmd.add_argument("--fallback-queue", help="queue of the default branch")
    purge_cmd = commands.add_parser(
        "purge-overdue", help="purge personal data past its purge moment (nightly sweep, now)"
    )
    purge_cmd.add_argument("--dry-run", action="store_true", help="only count, per group")
    sessions_cmd = commands.add_parser("sessions", help="admin sessions (ADR 0098)")
    sessions_actions = sessions_cmd.add_subparsers(dest="sessions_action", required=True)
    end_all_cmd = sessions_actions.add_parser("end-all", help="end every admin session now")
    end_all_cmd.add_argument(
        "--reason", required=True, choices=[r.value for r in SESSION_REASONS], help="why"
    )
    commands.add_parser(
        "rekey", help="seal every stored secret again under the current key (ADR 0094)"
    )
    commands.add_parser("version", help="print the release and commit of this image")
    commands.add_parser("update-claim", help="claim the waiting update request (host updater)")
    progress_cmd = commands.add_parser("update-progress", help="record the step an update starts")
    progress_cmd.add_argument("request_id", type=int)
    progress_cmd.add_argument("step", choices=sorted(s.value for s in REPORTED_STEPS))
    report_cmd = commands.add_parser("update-report", help="record an update's outcome")
    report_cmd.add_argument("request_id", type=int)
    report_cmd.add_argument("status", choices=sorted(s.value for s in OUTCOMES))
    report_cmd.add_argument("reason", nargs="?", default="")
    backup_cmd = commands.add_parser("backup-db", help="back up the database (data/backups)")
    backup_cmd.add_argument("name", nargs="?")
    backup_cmd.add_argument("--prune", action="store_true", help="delete backups older than 24 h")
    restore_cmd = commands.add_parser("restore-db", help="put a backup back (app stopped)")
    restore_cmd.add_argument("name")
    maintenance_cmd = commands.add_parser(
        "maintenance", help="maintenance mode of the whole installation (ADR 0038)"
    )
    maintenance_cmd.add_argument("action", choices=("on", "off", "status"))
    maintenance_cmd.add_argument(
        "--reason", choices=sorted(r.value for r in MaintenanceReason), default="other"
    )
    maintenance_cmd.add_argument("--by", choices=HOST_ACTORS, default=HOST_ACTORS[0])
    commands.add_parser("webhooks-list", help="list registrations: current, stale or foreign")
    reset = commands.add_parser("webhooks-reset", help="delete stale registrations (dry run)")
    reset.add_argument("--yes", action="store_true", help="really delete them")
    reset.add_argument(
        "--organisation",
        metavar="SLUG",
        help="only this organisation's own Webex addresses (ADR 0131)",
    )
    reset.add_argument(
        "--reregister", action="store_true", help="with --yes: run register-webhooks afterwards"
    )
    commands.add_parser("webhooks-health", help="token expiry and a signed delivery self-test")
    pseudonym_cmd = commands.add_parser(
        "client-pseudonym", help="pseudonym of an IP address in security events (ADR 0053)"
    )
    pseudonym_cmd.add_argument("address")
    oidc_cmd = commands.add_parser(
        "oidc-check", help="check the login configuration (no login started)"
    )
    oidc_cmd.add_argument(
        "--idp",
        metavar="KEY",
        help="check one organisation identity provider instead (ADR 0083 point 19)",
    )
    oidc_cmd.add_argument(
        "--claims",
        help="a JSON file with sample ID-token claims: print the grants and refused values "
        "they resolve to under the current mode and directory (ADR 0049 point 16)",
    )
    idp_cmd = commands.add_parser(
        "idp", help="an organisation identity provider, when the portal cannot be reached"
    )
    idp_actions = idp_cmd.add_subparsers(dest="idp_action", required=True)
    idp_actions.add_parser(
        "disable", help="switch one provider off (audited as system:cli)"
    ).add_argument("key")
    address_cmd = commands.add_parser("address-check", help="the round trip to the public address")
    address_cmd.add_argument(
        "--ca-file",
        help="trust only this CA bundle (PEM) instead of the host's, e.g. an internal CA",
    )
    evidence_cmd = commands.add_parser(
        "evidence", help="one report of what the application measures about itself (no secrets)"
    )
    evidence_cmd.add_argument("--format", choices=("markdown", "json"), default="markdown")
    evidence_cmd.add_argument(
        "--out", type=Path, metavar="DIR", help="write evidence.md and evidence.json there instead"
    )
    tls_cmd = commands.add_parser("tls-check", help="the certificate of the public address")
    tls_cmd.add_argument("--host", help="probe another server instead (stored nowhere)")
    tls_cmd.add_argument("--port", type=int, help="its port (default 443)")
    _closure_parser(commands)
    _config_parser(commands)
    settings_cmd = commands.add_parser("settings", help="show settings and their source")
    settings_actions = settings_cmd.add_subparsers(dest="action", required=True)
    settings_actions.add_parser("list", help="every setting: class, source, lock, value")
    show_cmd = settings_actions.add_parser("show", help="one setting in detail")
    show_cmd.add_argument("key", help="variable name, e.g. RATE_LIMIT_BOOKINGS")
    set_cmd = settings_actions.add_parser("set", help="change a class C setting (audited)")
    set_cmd.add_argument("key", help="variable name, e.g. ADMIN_SESSION_HOURS")
    set_cmd.add_argument("value", help="the new value, within the portal bounds")
    set_cmd.add_argument(
        "--hours",
        type=int,
        help="expiry of LOG_LEVEL (1-24 hours; TRACE at most TRACE_LEVEL_MAX_HOURS)",
    )
    reset_cmd = settings_actions.add_parser("reset", help="remove portal values (audited)")
    target = reset_cmd.add_mutually_exclusive_group(required=True)
    target.add_argument("key", nargs="?", help="variable name")
    target.add_argument("--all-class-c", action="store_true", help="every changeable value")
    commands.add_parser("settings-doc", help="print the settings reference as Markdown")
    commands.add_parser(
        "config-schema", help="print the JSON Schema of the configuration document (ADR 0099)"
    )
    commands.add_parser("logging-doc", help="print the logging reference as Markdown")
    commands.add_parser("reporting-doc", help="print the reporting metric catalogue as Markdown")
    commands.add_parser(
        "reporting-api-doc",
        help="print the usage API reference as Markdown (docs/reporting-api.md)",
    )
    commands.add_parser(
        "ensure-flows", help="give every group its legacy capacity pool and flows (ADR 0121)"
    )
    commands.add_parser("usage-backfill", help="turn existing bookings into usage facts (ADR 0117)")
    init_cmd = commands.add_parser("init", help="generate the bootstrap keys (first install)")
    init_cmd.add_argument("--out", type=Path, default=DEFAULT_PATH, metavar="PATH")
    args = parser.parse_args(argv)
    if args.command == "init":
        return _write(_init(args.out))
    if args.command == "version":
        sys.stdout.write(_version(Settings()))
        return 0
    if args.command == "client-pseudonym":
        pseudonym = ClientPseudonyms(client_pseudonym_key(Settings())).of(args.address)
        sys.stdout.write(f"{pseudonym}\n")
        return 0 if pseudonym != UNKNOWN_CALLER else 1
    if args.command == "oidc-check":
        if args.idp:
            return _write(asyncio.run(_idp_check(Settings(), args.idp)))
        if args.claims:
            sample = _read_claims(Path(args.claims))
            return _write(asyncio.run(_oidc_claims(Settings(), sample)))
        return _write(asyncio.run(_oidc_check(Settings())))
    if args.command == "idp":
        return _write(asyncio.run(_idp_disable(Settings(), args.key)))
    if args.command == "evidence":
        return _evidence_command(Settings(), args)
    if args.command == "purge-overdue":
        return _write(asyncio.run(_purge_overdue(Settings(), args.dry_run)))
    if args.command == "sessions":
        sys.stdout.write(asyncio.run(_sessions_end_all(Settings(), EndReason(args.reason))))
        return 0
    if args.command == "rekey":
        text, code = asyncio.run(_rekey(Settings()))
        sys.stdout.write(text)
        return code
    if args.command == "tls-check":
        return _write(asyncio.run(_tls_check(Settings(), args.host, args.port)))
    if args.command == "address-check":
        return _write(asyncio.run(_address_check(Settings(), _probe_trusting(args.ca_file))))
    if args.command == "closure":
        return _closure(Settings(), args)
    if args.command == "config":
        text, code = asyncio.run(_config(Settings(), args))
        sys.stdout.write(text)
        return code
    if args.command == "settings" and args.action in ("set", "reset"):
        text, code = asyncio.run(_change_setting(Settings(), args))
        sys.stdout.write(text)
        return code
    if args.command == "settings":
        text, code = _settings(Settings(), args.action, getattr(args, "key", None))
        sys.stdout.write(text)
        return code
    if args.command == "settings-doc":
        sys.stdout.write(render_settings_doc())
        return 0
    if args.command == "config-schema":
        sys.stdout.write(render_config_schema())
        return 0
    if args.command == "logging-doc":
        sys.stdout.write(render_logging_doc())
        return 0
    if args.command == "ensure-flows":
        line, code, is_error = asyncio.run(_ensure_flows(Settings()))
        (sys.stderr if is_error else sys.stdout).write(line)
        return code
    if args.command == "usage-backfill":
        sys.stdout.write(asyncio.run(_usage_backfill(Settings())))
        return 0
    if args.command == "reporting-doc":
        sys.stdout.write(render_reporting_doc())
        return 0
    if args.command == "reporting-api-doc":
        sys.stdout.write(render_reporting_api_doc())
        return 0
    if args.command == "update-claim":
        sys.stdout.write(asyncio.run(_update_claim(Settings())))
        return 0
    if args.command == "update-progress":
        text, code = asyncio.run(_update_progress(Settings(), args.request_id, args.step))
        sys.stdout.write(text)
        return code
    if args.command == "update-report":
        text, code = asyncio.run(
            _update_report(Settings(), args.request_id, args.status, args.reason)
        )
        sys.stdout.write(text)
        return code
    if args.command == "backup-db":
        sys.stdout.write(_backup(Settings(), args.name, prune=args.prune))
        return 0
    if args.command == "restore-db":
        sys.stdout.write(_restore(Settings(), args.name))
        return 0
    if args.command == "maintenance":
        sys.stdout.write(asyncio.run(_maintenance(Settings(), args.action, args.reason, args.by)))
        return 0
    if args.command == "webhooks-list":
        return _write(asyncio.run(_webhooks_list(Settings())))
    if args.command == "webhooks-reset" and args.organisation:
        if args.reregister:
            sys.stderr.write("--reregister is for the installation; use the card's button.\n")
            return 2
        return _write(
            asyncio.run(
                _organisation_webhooks_reset(Settings(), args.organisation, confirmed=args.yes)
            )
        )
    if args.command == "webhooks-reset":
        return _write(
            asyncio.run(_webhooks_reset(Settings(), confirmed=args.yes, reregister=args.reregister))
        )
    if args.command == "webhooks-health":
        return _write(asyncio.run(_webhooks_health(Settings())))
    if args.command == "seed-closures":
        return _write(asyncio.run(_seed_closures(Settings())))
    if args.command == "seed-demonstration":
        return _write(asyncio.run(_seed_demonstration(Settings())))
    if args.command == "seed-gated-records":
        return _write(asyncio.run(_seed_gated_records(Settings())))
    if args.command == "upgrade-path-check":
        return _write(asyncio.run(_upgrade_path_check(Settings(), args.image_version, args.stop)))
    if args.command == "seed":
        return _write(asyncio.run(_seed_upgrade_fixture(Settings(), args.bookings)))
    if args.command == "upgrade-check":
        state = asyncio.run(
            inspect_fixture(Settings().database_url, SystemClock().now() + UPGRADE_CHECK_AHEAD)
        )
        return _write(_upgrade_check(state, args.save, args.compare))
    if args.command == "authz-matrix":
        sys.stdout.write(render_markdown(Translator(load_catalogues())))
        return 0
    if args.command == "admin-map":
        sys.stdout.write(navigation.render_markdown(Translator(load_catalogues())))
        return 0
    if args.command == "wxcc-check":
        report, passed = asyncio.run(_wxcc_check(Settings()))
        sys.stdout.write(report)
        return 0 if passed else 1
    if args.command == "wxcc-config-check":
        report, passed_all = asyncio.run(_wxcc_config_check(Settings()))
        sys.stdout.write(report)
        return 0 if passed_all else 1
    if args.command == "wxcc-sample-flow":
        return _write(
            asyncio.run(_wxcc_sample_flow(Settings(), args.group, args.queue, args.fallback_queue))
        )
    if args.command == "register-webhooks":
        report = asyncio.run(_register_webhooks(Settings(), update_secret=args.update_secret))
        sys.stdout.write(report)
        return 1 if ": refused" in report or "no webhooks registered" in report else 0
    sys.stdout.write(asyncio.run(_seed_demo(Settings())))
    return 0


def _write(outcome: tuple[str, bool]) -> int:
    """Print a report; return exit code 0 when it passed, else 1."""
    report, ok = outcome
    sys.stdout.write(report)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
