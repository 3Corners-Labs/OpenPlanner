"""The updates page and banner (ADR 0029): superuser only, snooze per session, audited requests."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text

from app.adapters.db.engine import create_engine
from app.adapters.db.uow import SqlUnitOfWork
from app.config import Settings
from app.domain.data_migrations import DataMigrationProgress, MigrationState
from app.domain.update_service import UpdateService
from app.domain.updates import (
    LineStatus,
    ListedRelease,
    Release,
    ReleaseCheck,
    RunningVersion,
    SupportLine,
    UpdateStatus,
    UpdateStep,
    Version,
)
from app.web.static_assets import ASSETS
from tests.support.admin_site import ORG_ADMIN, SAME_ORIGIN, SUPER, Site, set_settings
from tests.support.domain import NOW

RELEASE = Release(Version(1, 4, 0), "https://github.com/acme/openplanner/releases/tag/v1.4.0")
BANNER = 'class="update-banner'
NOT_CHECKING = "zoekt niet naar nieuwe versies"


@pytest.fixture
def settings(settings: Settings, request: pytest.FixtureRequest) -> Settings:
    """The demo site running release 1.3.0; a test may pass more settings as its parameter."""
    extra = getattr(request, "param", {})
    return settings.model_copy(update={"app_version": "1.3.0", **extra})


@pytest.fixture
async def released(admin_db: str) -> None:
    """Store a release check that found 1.4.0, as the worker would."""
    engine = create_engine(admin_db)
    try:
        async with SqlUnitOfWork(engine).locked() as tx:
            await tx.save_release_check(ReleaseCheck(NOW, RELEASE))
    finally:
        await engine.dispose()


DOCS_LINE = "docs(adr): 0117 reporting on use (#558)"
DOCS_CHIP = "ontwerp of documentatie, niets gebouwd"
NO_BEHAVIOUR = "Geen verandering in hoe OpenPlanner werkt"


@pytest.fixture
async def listed(admin_db: str) -> None:
    """Store a check and its listing as the worker would: 1.4.0 builds, 1.3.1 is docs only."""
    patch = Release(Version(1, 3, 1), "https://github.com/acme/openplanner/releases/tag/v1.3.1")
    engine = create_engine(admin_db)
    try:
        async with SqlUnitOfWork(engine).locked() as tx:
            await tx.save_release_check(ReleaseCheck(NOW, RELEASE))
            await tx.save_release_listing(
                [
                    ListedRelease(
                        RELEASE.version,
                        RELEASE.url,
                        NOW,
                        f"feat(x): y (#9)\n{DOCS_LINE}\ndocs(x): <b>bold</b> (#10)",
                    ),
                    ListedRelease(patch.version, patch.url, NOW, DOCS_LINE),
                ]
            )
    finally:
        await engine.dispose()


def updates(site: Site) -> UpdateService:
    app = site.app
    found: UpdateService = app.state.update_service
    return found


@pytest.mark.usefixtures("listed")
async def test_picker_marks_docs_lines_and_a_version_that_changes_no_behaviour(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/updates")).text
    first, second = page.index("<code>1.4.0</code>"), page.index("<code>1.3.1</code>")
    newest, docs_only = page[first:second], page[second:]
    assert "feat(x): y (#9)" in newest
    assert DOCS_LINE in newest
    assert "docs(x): &lt;b&gt;bold&lt;/b&gt; (#10)" in newest  # markup in a note is escaped
    assert "<b>bold</b>" not in newest
    assert newest.count(DOCS_CHIP) == 2  # the two docs lines, not the feature
    assert NO_BEHAVIOUR not in newest  # a feature is built in 1.4.0
    assert docs_only.count(DOCS_CHIP) == 1
    assert NO_BEHAVIOUR in docs_only


async def test_page_lists_unfinished_data_migrations_with_their_progress(
    site: Site, admin_db: str
) -> None:
    engine = create_engine(admin_db)
    try:
        async with engine.begin() as connection:
            for name in ("backfill_example", "other_step"):
                await connection.execute(
                    text(
                        "INSERT INTO data_migrations (name, state, done, error) "
                        "VALUES (:n, 'pending', 0, '')"
                    ),
                    {"n": name},
                )
        async with SqlUnitOfWork(engine).locked() as tx:
            await tx.save_data_migration(
                DataMigrationProgress(
                    "backfill_example", MigrationState.PENDING, done=250, total=1000, updated_at=NOW
                )
            )
            await tx.save_data_migration(
                DataMigrationProgress("other_step", MigrationState.FAILED, error="OperationalError")
            )
    finally:
        await engine.dispose()
    await site.login_as(SUPER)

    page = (await site.client.get("/admin/updates")).text

    assert "<code>backfill_example</code>" in page
    assert "250 van 1000 rijen (25 %)" in page
    assert '<progress value="25" max="100"' in page
    assert "Mislukt, wordt vanzelf opnieuw geprobeerd" in page
    assert "Laatste fout: OperationalError" in page


async def test_page_has_no_data_migration_section_when_all_are_done(site: Site) -> None:
    await site.login_as(SUPER)
    assert "data-heading" not in (await site.client.get("/admin/updates")).text


@pytest.mark.usefixtures("released")
async def test_banner_tells_the_superuser_about_a_newer_release(site: Site) -> None:
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/")).text
    assert BANNER in page
    assert "1.4.0" in page
    assert "1.3.0" in page
    assert 'href="/admin/updates"' in page


@pytest.mark.usefixtures("released")
async def test_no_banner_and_no_page_for_an_organisation_admin(site: Site) -> None:
    await site.login_as(ORG_ADMIN)
    assert BANNER not in (await site.client.get("/admin/")).text
    assert (await site.client.get("/admin/updates")).status_code == 403


@pytest.mark.usefixtures("released")
async def test_snooze_hides_the_banner_for_an_hour(site: Site) -> None:
    await site.login_as(SUPER)
    snoozed = await site.client.post(
        "/admin/updates/snooze", data={"next": "/admin/audit"}, headers=SAME_ORIGIN
    )
    assert snoozed.status_code == 303
    assert snoozed.headers["location"] == "/admin/audit"
    assert BANNER not in (await site.client.get("/admin/")).text
    assert "1.4.0" in (await site.client.get("/admin/updates")).text  # the page stays
    site.clock.advance(timedelta(minutes=60))
    assert BANNER in (await site.client.get("/admin/")).text


@pytest.mark.parametrize("settings", [{"update_repository": "acme/openplanner"}], indirect=True)
async def test_page_knows_the_worker_checks_for_releases(site: Site) -> None:
    # Web never looks up releases itself (the worker does), but UPDATE_REPOSITORY is set.
    await site.login_as(SUPER)
    assert NOT_CHECKING not in (await site.client.get("/admin/updates")).text


async def test_page_says_when_nobody_checks_for_releases(site: Site) -> None:
    await site.login_as(SUPER)
    assert NOT_CHECKING in (await site.client.get("/admin/updates")).text


COMMIT = "ce5602a8f4e1b2c3d4e5f60718293a4b5c6d7e8f"


@pytest.mark.parametrize(
    "settings",
    [{"app_commit": COMMIT, "update_repository": "acme/openplanner"}],
    indirect=True,
)
async def test_page_names_the_commit_the_image_was_built_from(site: Site) -> None:
    # ADR 0052: version and commit together say which fixes run here.
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/updates")).text
    assert "<code>ce5602a8f4e1</code>" in page
    assert f'href="https://github.com/acme/openplanner/commit/{COMMIT}"' in page


async def test_page_says_when_the_commit_is_unknown(site: Site) -> None:
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/updates")).text
    assert "Commit" in page
    assert "/commit/" not in page


async def test_snooze_never_redirects_off_the_portal(site: Site) -> None:
    await site.login_as(SUPER)
    snoozed = await site.client.post(
        "/admin/updates/snooze", data={"next": "https://evil.example/"}, headers=SAME_ORIGIN
    )
    assert snoozed.headers["location"] == "/admin/"


@pytest.mark.usefixtures("released")
async def test_request_update_and_cancel_it(site: Site) -> None:
    await site.login_as(SUPER)
    requested = await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    assert requested.status_code == 303
    assert requested.headers["location"] == "/admin/updates?done=update_requested"
    page = (await site.client.get("/admin/updates")).text
    assert "1.4.0" in page
    history = await updates(site).overview(SUPER)
    assert history.open is not None
    cancel = f"/admin/updates/requests/{history.open.id}/cancel"
    cancelled = await site.client.post(cancel, headers=SAME_ORIGIN)
    assert cancelled.headers["location"] == "/admin/updates?done=request_cancelled"
    assert (await updates(site).overview(SUPER)).history[0].status is UpdateStatus.CANCELLED


@pytest.mark.usefixtures("released")
@pytest.mark.parametrize(
    "settings",
    [{"update_repository": "acme/openplanner", "update_check_minutes": 15}],
    indirect=True,
)
async def test_check_now_asks_the_worker_and_the_page_says_so(site: Site) -> None:
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/updates")).text
    assert "elke 15 minuten" in page
    assert "Nu controleren" in page
    asked = await site.client.post("/admin/updates/check", headers=SAME_ORIGIN)
    assert asked.status_code == 303
    assert asked.headers["location"] == "/admin/updates?done=check_requested"
    page = (await site.client.get("/admin/updates?done=check_requested")).text
    assert "Controle aangevraagd" in page
    assert (await updates(site).overview(SUPER)).check_requested


async def test_check_now_is_refused_when_nobody_checks(site: Site) -> None:
    await site.login_as(SUPER)
    refused = await site.client.post("/admin/updates/check", headers=SAME_ORIGIN)
    assert refused.status_code == 409
    forged = await site.client.post(
        "/admin/updates/check", headers={"sec-fetch-site": "cross-site"}
    )
    assert forged.status_code == 403


@pytest.mark.usefixtures("released")
async def test_a_second_request_is_refused_on_the_page(site: Site) -> None:
    await site.login_as(SUPER)
    await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    again = await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    assert again.status_code == 409
    assert 'role="alert"' in again.text


async def test_request_without_a_release_is_refused(site: Site) -> None:
    await site.login_as(SUPER)
    refused = await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    assert refused.status_code == 409


@pytest.mark.usefixtures("released")
async def test_requests_need_the_same_origin(site: Site) -> None:
    await site.login_as(SUPER)
    forged = await site.client.post(
        "/admin/updates/update", headers={"sec-fetch-site": "cross-site"}
    )
    assert forged.status_code == 403
    assert (await updates(site).overview(SUPER)).open is None


@pytest.mark.usefixtures("released")
async def test_requests_need_a_fresh_login(site: Site) -> None:
    await site.login_as(SUPER)
    site.clock.advance(timedelta(minutes=61))
    stale = await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    assert stale.status_code == 303
    assert stale.headers["location"].startswith("/admin/login")
    assert (await updates(site).overview(SUPER)).open is None


@pytest.mark.usefixtures("released")
async def test_waiting_request_is_shown_in_the_banner(site: Site) -> None:
    await site.login_as(SUPER)
    await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    page = (await site.client.get("/admin/")).text
    assert BANNER in page
    assert "update-banner--progress" in page


PROGRESS = "/admin/updates/progress"


async def claimed_request(site: Site) -> int:
    """Request an update as the superuser and let the updater claim it; return its id."""
    await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    started = await updates(site).claim()
    assert started is not None
    return started.id or 0


def poll_url(html: str) -> str | None:
    """Return the fragment's poll URL, or ``None`` when it no longer polls."""
    marker = 'data-poll="'
    if marker not in html:
        return None
    return html.split(marker, 1)[1].split('"', 1)[0].replace("&amp;", "&")


@pytest.mark.usefixtures("released")
async def test_page_shows_the_steps_and_loads_the_poller_while_a_request_is_open(
    site: Site,
) -> None:
    await site.login_as(SUPER)
    before = await site.client.get("/admin/updates")
    assert "live-region.js" not in before.text
    assert "script-src" not in before.headers["content-security-policy"]
    await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    page = await site.client.get("/admin/updates")
    assert f'<script src="{ASSETS.url("live-region.js")}" defer></script>' in page.text
    assert "update-progress.js" not in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert 'data-live data-heading="open-heading"' in page.text
    assert "data-live-fragment" in page.text
    assert 'data-poll-seconds="5"' in page.text
    assert "data-live-announce" in page.text
    assert 'aria-current="step"' in page.text
    assert "Wachten tot de updater het verzoek oppakt" in page.text
    assert BANNER not in page.text  # the page itself shows the request


@pytest.mark.usefixtures("released")
async def test_progress_fragment_answers_only_when_something_changed(site: Site) -> None:
    await site.login_as(SUPER)
    request_id = await claimed_request(site)
    first = await site.client.get(PROGRESS)
    assert first.status_code == 200
    assert "<html" not in first.text
    url = poll_url(first.text)
    assert url is not None
    assert url.startswith(PROGRESS + "?seen=")
    assert "data-live-fragment" in first.text
    assert "data-live-status" in first.text  # what live-region.js announces after a swap
    assert (await site.client.get(url)).status_code == 204
    await updates(site).report_step(request_id, UpdateStep.BACKING_UP)
    moved = await site.client.get(url)
    assert moved.status_code == 200
    assert "Back-up van de database maken" in moved.text
    assert poll_url(moved.text) not in (None, url)


@pytest.mark.usefixtures("released")
async def test_progress_fragment_stops_polling_with_the_outcome(site: Site) -> None:
    await site.login_as(SUPER)
    request_id = await claimed_request(site)
    await updates(site).report(request_id, UpdateStatus.ROLLED_BACK, "health_check_failed")
    ended = await site.client.get(PROGRESS + "?seen=x")
    assert ended.status_code == 200
    assert poll_url(ended.text) is None
    assert "Teruggedraaid" in ended.text
    assert 'href="/admin/updates"' in ended.text


@pytest.mark.usefixtures("released")
async def test_banner_elsewhere_names_the_current_step(site: Site) -> None:
    await site.login_as(SUPER)
    request_id = await claimed_request(site)
    await updates(site).report_step(request_id, UpdateStep.VERIFYING)
    page = (await site.client.get("/admin/")).text
    assert "update-banner--progress" in page
    assert "Handtekening controleren" in page


async def test_progress_fragment_refuses_an_organisation_admin(site: Site) -> None:
    await site.login_as(ORG_ADMIN)
    assert (await site.client.get(PROGRESS)).status_code == 403


@pytest.fixture
async def changed_outside(admin_db: str) -> None:
    """Two running versions, the newest without a request: a change made on the server."""
    engine = create_engine(admin_db)
    try:
        async with SqlUnitOfWork(engine).locked() as tx:
            await tx.add_running_version(RunningVersion("1.2.0", "a" * 40, NOW))
            await tx.add_running_version(
                RunningVersion("1.3.0", "b" * 40, NOW + timedelta(hours=1))
            )
    finally:
        await engine.dispose()


@pytest.mark.usefixtures("released", "changed_outside")
async def test_the_history_names_who_did_what_and_warns_about_a_change_from_outside(
    site: Site,
) -> None:
    """ADR 0067: the history is the audit log of the updates, with a By column."""
    await site.login_as(SUPER)
    await site.client.post("/admin/updates/update", headers=SAME_ORIGIN)
    history = await updates(site).overview(SUPER)
    assert history.open is not None
    await site.client.post(f"/admin/updates/requests/{history.open.id}/cancel", headers=SAME_ORIGIN)

    page = (await site.client.get("/admin/updates")).text

    assert "buiten het portaal om" in page  # the notice about the change from outside
    assert "1.3.0" in page
    assert ">Door<" in page
    assert "Update aangevraagd" in page
    assert "Aanvraag ingetrokken" in page
    assert "<code>1.3.0</code> → <code>1.4.0</code>" in page
    assert 'href="/admin/audit?subject=updates"' in page
    # The updater's steps are not in the summary.
    assert "update.pulling" not in page


# ADR 0116 point 9: apply_after, line, window and support on the updates page.


@pytest.mark.usefixtures("released")
async def test_a_request_may_wait_until_a_moment_in_the_portals_zone(site: Site) -> None:
    await site.login_as(SUPER)

    requested = await site.client.post(
        "/admin/updates/update",
        data={"apply_after": "01-01-2099", "apply_after_time": "12:00"},
        headers=SAME_ORIGIN,
    )

    assert requested.status_code == 303
    history = await updates(site).overview(SUPER)
    assert history.open is not None
    assert history.open.apply_after == datetime(2099, 1, 1, 11, 0, tzinfo=UTC)  # 12:00 CET
    page = (await site.client.get("/admin/updates")).text
    assert "De updater begint vanaf" in page


@pytest.mark.usefixtures("released")
async def test_a_moment_that_is_no_moment_is_refused_with_its_reason(site: Site) -> None:
    await site.login_as(SUPER)

    refused = await site.client.post(
        "/admin/updates/update",
        data={"apply_after": "tomorrow", "apply_after_time": "12:00"},
        headers=SAME_ORIGIN,
    )

    assert refused.status_code == 422
    assert 'aria-invalid="true"' in refused.text
    assert (await updates(site).overview(SUPER)).open is None


@pytest.mark.parametrize(
    "settings",
    [{"update_line": "1.3", "update_window": "sun 03:00-05:00"}],
    indirect=True,
)
@pytest.mark.usefixtures("released")
async def test_the_page_shows_the_line_the_window_and_its_next_opening(site: Site) -> None:
    await site.login_as(SUPER)

    page = (await site.client.get("/admin/updates")).text

    assert "Lijn" in page
    assert "<code>1.3</code>" in page
    assert "zo 03:00–05:00" in page
    assert "Volgende opening" in page
    assert 'name="apply_after"' not in page  # 1.4.0 is not on line 1.3: nothing to request


@pytest.mark.usefixtures("released")
async def test_the_page_shows_the_support_of_the_running_line(site: Site, admin_db: str) -> None:
    engine = create_engine(admin_db)
    try:
        async with SqlUnitOfWork(engine).locked() as tx:
            support = (SupportLine("1.4", LineStatus.SUPPORTED),)
            await tx.save_release_check(ReleaseCheck(NOW, RELEASE, support=support))
    finally:
        await engine.dispose()
    await site.login_as(SUPER)

    page = (await site.client.get("/admin/updates")).text

    assert "Ondersteuning van deze lijn" in page
    assert "Niet meer ondersteund" in page  # 1.3 is not listed: it has ended


@pytest.mark.usefixtures("released")
async def test_a_moment_no_clock_can_hold_is_refused_not_a_server_error(site: Site) -> None:
    await site.login_as(SUPER)

    refused = await site.client.post(
        "/admin/updates/update",
        data={"apply_after": "01-01-0001", "apply_after_time": "00:00"},
        headers=SAME_ORIGIN,
    )

    assert refused.status_code == 422


# The channel card (ADR 0059, 0065): the same settings and rules as Advanced settings.

CHANNEL_FIELD = 'name="update_channel"'
CHANNEL_POST = "/admin/updates/channel"


async def test_the_superuser_chooses_the_channel_on_the_page(site: Site) -> None:
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/updates")).text
    assert f'action="{CHANNEL_POST}"' in page
    assert CHANNEL_FIELD in page
    assert 'name="update_auto_apply"' in page
    assert "/admin/settings/values#topic-updates" in page  # line and window live there


async def test_choosing_the_channel_stores_the_setting_and_audits_it(site: Site) -> None:
    await site.login_as(SUPER)
    saved = await site.client.post(
        CHANNEL_POST,
        data={"update_channel": "rc", "update_auto_apply": "true"},
        headers=SAME_ORIGIN,
    )
    assert saved.status_code == 303
    page = (await site.client.get("/admin/updates")).text
    assert '<option value="rc" selected>' in page
    assert '<option value="true" selected>' in page
    audit = (await site.client.get("/admin/audit?subject=settings")).text
    assert "update_channel" in audit


async def test_an_unchanged_value_is_not_written_again(site: Site) -> None:
    await site.login_as(SUPER)
    saved = await site.client.post(
        CHANNEL_POST,
        data={"update_channel": "release", "update_auto_apply": "false"},
        headers=SAME_ORIGIN,
    )
    assert saved.status_code == 303
    assert "update_channel" not in (await site.client.get("/admin/audit?subject=settings")).text


async def test_an_unknown_channel_is_refused_with_a_message(site: Site) -> None:
    await site.login_as(SUPER)
    refused = await site.client.post(
        CHANNEL_POST, data={"update_channel": "beta"}, headers=SAME_ORIGIN
    )
    assert refused.status_code == 409
    assert '<option value="beta"' not in refused.text


@pytest.mark.parametrize("settings", [{"environment": "prod"}], indirect=True)
async def test_rc_stays_refused_in_production(site: Site) -> None:
    await site.login_as(SUPER)
    refused = await site.client.post(
        CHANNEL_POST, data={"update_channel": "rc"}, headers=SAME_ORIGIN
    )
    assert refused.status_code == 409
    assert 'id="error-update_channel"' in refused.text  # the refusal sits at the field
    assert '<option value="rc" selected>' not in (await site.client.get("/admin/updates")).text


async def test_an_organisation_admin_may_not_change_the_channel(site: Site) -> None:
    await site.login_as(ORG_ADMIN)
    refused = await site.client.post(
        CHANNEL_POST, data={"update_channel": "rc"}, headers=SAME_ORIGIN
    )
    assert refused.status_code == 403


@pytest.fixture
def lock_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UPDATE_CHANNEL", "release")


@pytest.mark.usefixtures("lock_channel")
async def test_a_locked_channel_shows_its_variable_and_no_control(site: Site) -> None:
    await site.login_as(SUPER)
    page = (await site.client.get("/admin/updates")).text
    assert CHANNEL_FIELD not in page
    assert "<code>UPDATE_CHANNEL</code>" in page
    assert 'name="update_auto_apply"' in page  # only the locked value loses its control


@pytest.mark.usefixtures("lock_channel")
async def test_posting_a_locked_channel_is_refused(site: Site) -> None:
    await site.login_as(SUPER)
    refused = await site.client.post(
        CHANNEL_POST, data={"update_channel": "rc"}, headers=SAME_ORIGIN
    )
    assert refused.status_code == 409


@pytest.mark.usefixtures("listed")
async def test_every_offered_version_links_to_its_notes_on_the_public_page(site: Site) -> None:
    """ADR 0142: the notes for readers are one click away, next to the release on GitHub."""
    await site.login_as(SUPER)

    page = (await site.client.get("/admin/updates")).text

    assert 'href="https://openplanner.nl/release-notes/#v1.4.0"' in page
    assert 'href="https://openplanner.nl/release-notes/#v1.3.1"' in page
    assert "Wat is er nieuw (release notes)" in page
    assert page.count("Deze versie op GitHub") == 2
    assert f'href="{RELEASE.url}"' in page


@pytest.mark.usefixtures("released")
async def test_without_a_public_page_the_release_on_github_is_the_only_link(site: Site) -> None:
    await site.login_as(SUPER)
    with_page = (await site.client.get("/admin/updates")).text
    set_settings(site, release_notes_url=None)

    without = (await site.client.get("/admin/updates")).text

    assert 'href="https://openplanner.nl/release-notes/#v1.4.0"' in with_page
    assert "openplanner.nl/release-notes" not in without
    assert "Deze versie op GitHub" not in without
    assert f'href="{RELEASE.url}"' in without
