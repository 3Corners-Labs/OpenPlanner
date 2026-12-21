"""GitHub releases adapter (ADR 0029) against recorded responses."""

from collections.abc import Callable, Sequence
from datetime import UTC, datetime

import httpx
import pytest

from app.adapters.releases import (
    LISTED,
    PAGES,
    PER_PAGE,
    GitHubReleases,
    running_version,
    update_service,
)
from app.config import Settings
from app.domain.ports import IntegrationError
from app.domain.updates import (
    NOTES_CHARS,
    LineStatus,
    ListedRelease,
    SupportLine,
    Version,
    plain_notes,
)
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork
from tests.support.domain import DEMO_SUPERUSER

LATEST = {  # recorded shape of one item of GET /repos/{owner}/{repo}/releases (trimmed)
    "url": "https://api.github.com/repos/acme/openplanner/releases/1",
    "html_url": "https://github.com/acme/openplanner/releases/tag/v1.4.0",
    "tag_name": "v1.4.0",
    "name": "v1.4.0",
    "draft": False,
    "prerelease": False,
    "published_at": "2026-10-26T12:00:00Z",
    "body": (
        "## What's Changed\n"
        "* feat(queue): own queue by @cyberbeuk in https://github.com/acme/openplanner/pull/88\n"
        "* fix(video): time zone by @someone in https://github.com/acme/openplanner/pull/90\n"
        "\n\n**Full Changelog**: https://github.com/acme/openplanner/compare/v1.3.0...v1.4.0"
    ),
}
RELEASE = ListedRelease(
    Version(1, 4, 0),
    LATEST["html_url"],
    datetime(2026, 10, 26, 12, tzinfo=UTC),
    "feat(queue): own queue (#88)\nfix(video): time zone (#90)",
)


def _releases(
    handler: Callable[[httpx.Request], httpx.Response], token: str | None = None
) -> GitHubReleases:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GitHubReleases(http, "acme/openplanner", token)


async def test_the_listing_is_read_from_tag_page_time_and_notes() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[LATEST])

    listing = await _releases(handler).listing()
    assert listing == [RELEASE]
    assert (
        str(seen[0].url)
        == f"https://api.github.com/repos/acme/openplanner/releases?per_page={PER_PAGE}&page=1"
    )
    assert seen[0].headers["accept"] == "application/vnd.github+json"
    assert "authorization" not in seen[0].headers


async def test_token_is_sent_for_a_private_repository() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[LATEST])

    await _releases(handler, token="github_pat_x").listing()
    assert seen[0].headers["authorization"] == "Bearer github_pat_x"


async def test_no_release_yet_is_an_empty_listing() -> None:
    assert await _releases(lambda _: httpx.Response(404, json={})).listing() == []
    assert await _releases(lambda _: httpx.Response(200, json=[])).listing() == []
    assert await _releases(lambda _: httpx.Response(200, json={"x": 1})).listing() == []


@pytest.mark.parametrize(
    "item",
    [
        {**LATEST, "tag_name": "nightly"},
        {**LATEST, "html_url": "https://evil.example/notes"},
        {**LATEST, "html_url": "https://github.com/other/repo/releases/tag/v1.4.0"},
        {**LATEST, "tag_name": 5},
        {**LATEST, "draft": True},
        {"message": "unexpected"},
        "text",
    ],
)
async def test_a_release_that_is_no_version_a_draft_or_a_foreign_page_is_skipped(
    item: object,
) -> None:
    listing = await _releases(lambda _: httpx.Response(200, json=[item, LATEST])).listing()
    assert listing == [RELEASE]


async def test_candidates_are_listed_with_releases_and_odd_dates_are_none() -> None:
    candidate = {
        **LATEST,
        "html_url": "https://github.com/acme/openplanner/releases/tag/v1.5.0-rc.2",
        "tag_name": "v1.5.0-rc.2",
        "prerelease": True,
        "published_at": "yesterday",
        "body": None,
    }
    listing = await _releases(lambda _: httpx.Response(200, json=[candidate, LATEST])).listing()
    assert listing[0] == ListedRelease(Version(1, 5, 0, 2), candidate["html_url"], None, "")
    assert listing[1] == RELEASE


def test_notes_become_plain_pr_titles_and_numbers() -> None:
    assert plain_notes(LATEST["body"]) == RELEASE.notes
    assert (
        plain_notes("- [docs](https://x.example) by @me in https://github.com/a/b/pull/7")
        == "docs (#7)"
    )
    assert plain_notes("") == ""
    assert len(plain_notes("x" * 5000)) == NOTES_CHARS


@pytest.mark.parametrize(
    ("status", "code"), [(401, "unauthorized"), (429, "rate_limited"), (502, "server_error")]
)
async def test_refusals_become_integration_errors(status: int, code: str) -> None:
    with pytest.raises(IntegrationError) as caught:
        await _releases(lambda _: httpx.Response(status)).listing()
    assert caught.value.code == code


async def test_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(IntegrationError) as caught:
        await _releases(handler).listing()
    assert caught.value.code == "unreachable"


def test_running_version_comes_from_the_image() -> None:
    assert running_version(Settings(environment="dev", app_version="1.4.0")) == Version(1, 4, 0)
    assert running_version(Settings(environment="dev", app_version="main")) is None
    assert running_version(Settings(environment="dev")) is None


async def test_update_service_checks_only_with_a_repository() -> None:
    uow, clock = InMemoryUnitOfWork(), FixedClock()
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(404))
    ) as http:
        off = update_service(Settings(environment="dev"), uow, clock, http)
        on = update_service(
            Settings(environment="dev", update_repository="acme/openplanner"), uow, clock, http
        )
        assert not await off.check_if_due()
        assert await on.check_if_due()


async def test_web_process_never_looks_up_but_knows_the_worker_does() -> None:
    uow, clock = InMemoryUnitOfWork(), FixedClock()
    repository = Settings(environment="dev", update_repository="acme/openplanner")
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(500))
    ) as http:
        web = update_service(repository, uow, clock, http, lookup=False)
        assert not await web.check_if_due()
    assert (await web.overview(DEMO_SUPERUSER)).enabled


async def test_the_channel_decides_what_the_check_calls_the_latest(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADR 0059, 0067: the adapter lists everything; the channel is applied by the domain."""
    candidate = {
        **LATEST,
        "html_url": "https://github.com/acme/openplanner/releases/tag/v1.5.0-rc.2",
        "tag_name": "v1.5.0-rc.2",
        "prerelease": True,
    }
    http = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=[candidate, LATEST]))
    )
    monkeypatch.setenv("UPDATE_REPOSITORY", "acme/openplanner")
    monkeypatch.setenv("APP_VERSION", "1.3.0")
    for channel, latest in (("release", Version(1, 4, 0)), ("rc", Version(1, 5, 0, 2))):
        monkeypatch.setenv("UPDATE_CHANNEL", channel)
        uow = InMemoryUnitOfWork()
        service = update_service(Settings(environment="test"), uow, FixedClock(), http)
        assert await service.check_if_due()
        overview = await service.overview(DEMO_SUPERUSER)
        assert overview.check is not None
        assert overview.check.latest is not None
        assert overview.check.latest.version == Version(1, 5, 0, 2)  # the newest of all
        assert overview.newest is not None
        assert overview.newest.version == latest  # the newest on this channel
        assert [item.version for item in overview.offered][0] == latest
        assert len(uow.state.release_listing) == 2


def _candidate(number: int, base: str = "1.5.0") -> dict[str, object]:
    return {
        **LATEST,
        "html_url": f"https://github.com/acme/openplanner/releases/tag/v{base}-rc.{number}",
        "tag_name": f"v{base}-rc.{number}",
        "prerelease": True,
        "body": "",
    }


def _paged(
    items: Sequence[object], seen: list[httpx.Request] | None = None
) -> Callable[[httpx.Request], httpx.Response]:
    """Serve ``items`` the way GitHub pages them: ``per_page``, ``page`` and ``Link: next``."""

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if request.url.path.endswith("/releases/latest"):
            return httpx.Response(404, json={"message": "Not Found"})
        size = int(request.url.params.get("per_page", "30"))
        page = int(request.url.params.get("page", "1"))
        served = list(items[(page - 1) * size : page * size])
        headers = {}
        if page * size < len(items):
            following = request.url.copy_set_param("page", str(page + 1))
            headers["Link"] = f'<{following}>; rel="next"'
        return httpx.Response(200, json=served, headers=headers)

    return handler


# The first page of the real repository on 2026-12-20: neither by date nor by version.
OBSERVED_ORDER = [
    *(_candidate(n, "0.7.0") for n in range(99, 52, -1)),
    *(_candidate(n, "0.7.0") for n in range(115, 99, -1)),
    *(_candidate(n, "0.7.0") for n in range(52, 0, -1)),
]


async def test_the_newest_is_the_highest_version_whatever_order_the_api_lists() -> None:
    listing = await _releases(_paged(OBSERVED_ORDER)).listing()

    ranked = sorted(listing, key=lambda item: item.version, reverse=True)
    assert str(ranked[0].version) == "0.7.0-rc.115"
    assert len(listing) == LISTED
    assert {str(item.version) for item in listing} == {
        f"0.7.0-rc.{n}" for n in range(115, 115 - LISTED, -1)
    }


async def test_an_installation_on_rc_99_is_offered_rc_115(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(_paged(OBSERVED_ORDER)))
    monkeypatch.setenv("UPDATE_REPOSITORY", "acme/openplanner")
    monkeypatch.setenv("APP_VERSION", "0.7.0-rc.99")
    monkeypatch.setenv("UPDATE_CHANNEL", "rc")
    service = update_service(Settings(environment="test"), InMemoryUnitOfWork(), FixedClock(), http)

    assert await service.check_if_due()

    overview = await service.overview(DEMO_SUPERUSER)
    assert overview.check is not None
    assert overview.check.latest is not None
    assert str(overview.check.latest.version) == "0.7.0-rc.115"
    assert overview.available is not None
    assert str(overview.available.version) == "0.7.0-rc.115"
    assert [str(item.version) for item in overview.offered][:2] == [
        "0.7.0-rc.115",
        "0.7.0-rc.114",
    ]


async def test_the_listing_follows_the_next_page() -> None:
    seen: list[httpx.Request] = []
    items = [*(_candidate(n) for n in range(PER_PAGE, 0, -1)), LATEST, _candidate(101)]

    listing = await _releases(_paged(items, seen)).listing()

    assert [request.url.params["page"] for request in seen] == ["1", "2"]
    assert RELEASE in listing
    assert (
        ListedRelease(
            Version(1, 5, 0, 101), str(_candidate(101)["html_url"]), RELEASE.published_at, ""
        )
        in listing
    )


async def test_a_last_page_without_next_ends_the_listing() -> None:
    seen: list[httpx.Request] = []

    await _releases(_paged([_candidate(2), LATEST], seen)).listing()

    assert [request.url.params["page"] for request in seen] == ["1"]


async def test_a_tag_on_two_pages_is_listed_once() -> None:
    # A release published during the read pushes the last of page 1 onto page 2.
    first = [_candidate(n) for n in range(PER_PAGE + 1, 1, -1)]
    second = [first[-1], LATEST]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["page"] == "1":
            return httpx.Response(200, json=first, headers={"Link": '<x?page=2>; rel="next"'})
        return httpx.Response(200, json=second)

    listing = await _releases(handler).listing()

    versions = [item.version for item in listing]
    assert len(versions) == len(set(versions))
    assert RELEASE in listing


async def test_no_more_than_the_page_ceiling_is_read() -> None:
    seen: list[httpx.Request] = []
    items = [_candidate(n) for n in range(PER_PAGE * (PAGES + 2), 0, -1)]

    listing = await _releases(_paged(items, seen)).listing()

    pages = [request for request in seen if not request.url.path.endswith("/latest")]
    assert len(pages) == PAGES
    assert len(listing) == LISTED
    assert str(max(item.version for item in listing)) == f"1.5.0-rc.{PER_PAGE * (PAGES + 2)}"


async def test_past_the_ceiling_the_latest_release_beats_an_older_one_read() -> None:
    # The pages read hold v1.3.0; the newer v1.4.0 sits on a page past the ceiling.
    older = {
        **LATEST,
        "html_url": "https://github.com/acme/openplanner/releases/tag/v1.3.0",
        "tag_name": "v1.3.0",
    }
    items = [older, *(_candidate(n) for n in range(PER_PAGE * (PAGES + 1), 0, -1))]
    seen: list[httpx.Request] = []
    paged = _paged(items, seen)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/releases/latest"):
            seen.append(request)
            return httpx.Response(200, json=LATEST)
        return paged(request)

    listing = await _releases(handler).listing()

    assert any(request.url.path.endswith("/releases/latest") for request in seen)
    releases = [item for item in listing if not item.version.is_candidate]
    assert releases == [RELEASE]


async def test_a_failing_later_page_fails_the_whole_check() -> None:
    # A partial listing could offer an older version as the newest; the next check retries.
    first = [_candidate(n) for n in range(PER_PAGE, 0, -1)]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["page"] == "1":
            return httpx.Response(200, json=first, headers={"Link": '<x?page=2>; rel="next"'})
        return httpx.Response(502)

    with pytest.raises(IntegrationError) as caught:
        await _releases(handler).listing()
    assert caught.value.code == "server_error"


async def test_a_release_beyond_the_newest_candidates_is_kept_without_asking_latest() -> None:
    seen: list[httpx.Request] = []
    items = [LATEST, *(_candidate(n) for n in range(1, LISTED + 5))]

    listing = await _releases(_paged(items, seen)).listing()

    assert RELEASE in listing
    assert sum(item.version.is_candidate for item in listing) == LISTED
    assert not any(request.url.path.endswith("/latest") for request in seen)


async def test_a_page_of_candidates_is_completed_with_the_latest_release() -> None:
    # Audit v0.4.0 P2 (#514): thirty candidates after a release push it off the first page.
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path.endswith("/releases/latest"):
            return httpx.Response(200, json=LATEST)
        return httpx.Response(200, json=[_candidate(n) for n in range(30, 0, -1)])

    listing = await _releases(handler).listing()

    assert RELEASE in listing
    assert sum(item.version.is_candidate for item in listing) == 30
    assert seen == ["/repos/acme/openplanner/releases", "/repos/acme/openplanner/releases/latest"]


async def test_a_page_with_a_release_is_one_request() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json=[_candidate(2), LATEST])

    await _releases(handler).listing()

    assert seen == ["/repos/acme/openplanner/releases"]


async def test_candidates_without_any_release_stay_candidates() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/releases/latest"):
            return httpx.Response(404, json={"message": "Not Found"})
        return httpx.Response(200, json=[_candidate(1)])

    listing = await _releases(handler).listing()

    assert [str(item.version) for item in listing] == ["1.5.0-rc.1"]


async def test_a_failing_latest_request_fails_the_check() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/releases/latest"):
            return httpx.Response(500)
        return httpx.Response(200, json=[_candidate(1)])

    with pytest.raises(IntegrationError):
        await _releases(handler).listing()


# ADR 0116 point 9: the support index.


async def test_the_support_index_is_read_raw_from_the_repository() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text='{"lines": [{"line": "1.4", "status": "security"}]}')

    lines = await _releases(handler).support()

    assert lines == (SupportLine("1.4", LineStatus.SECURITY),)
    assert seen[0].url.path == "/repos/acme/openplanner/contents/support.json"
    assert seen[0].headers["accept"] == "application/vnd.github.raw+json"


async def test_no_support_index_is_none_and_a_failure_is_an_integration_error() -> None:
    assert await _releases(lambda _: httpx.Response(404)).support() is None
    assert await _releases(lambda _: httpx.Response(200, text="not json")).support() is None
    with pytest.raises(IntegrationError):
        await _releases(lambda _: httpx.Response(500)).support()


def test_a_title_with_by_and_a_name_in_it_keeps_its_words() -> None:
    body = "* docs: sort by @decorator by @alice in https://github.com/o/r/pull/40"

    assert plain_notes(body) == "docs: sort by @decorator (#40)"


def test_the_author_suffix_of_a_bot_goes_too() -> None:
    body = "* chore(deps): bump x by @dependabot[bot] in https://github.com/o/r/pull/12"

    assert plain_notes(body) == "chore(deps): bump x (#12)"


def test_the_notes_for_the_website_are_no_line_and_the_readers_lines_stay() -> None:
    """ADR 0144: a release's text opens with its notes as data in a comment, then in English."""
    body = (
        "<!-- openplanner-release-notes/1 "
        '{"notes":[{"kind":"fixed","nl":"a","en":"b","pr":12}]} -->\n'
        "## Release notes\n\n- **Fixed:** A fault is gone. (#12)\n\n"
        "## What's Changed\n* fix(x): y by @me in https://github.com/a/b/pull/12\n"
    )

    assert plain_notes(body) == "Release notes\nFixed: A fault is gone. (#12)\nfix(x): y (#12)"
