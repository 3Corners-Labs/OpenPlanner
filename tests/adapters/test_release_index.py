"""The release index of a bundle (ADR 0116 point 11): file and https location, same rules."""

import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.adapters.release_index import ReleaseIndex
from app.adapters.releases import GitHubReleases, update_service
from app.config import Settings
from app.domain.ports import IntegrationError
from app.domain.updates import LineStatus, SupportLine, Version
from tests.fakes.clock import FixedClock
from tests.fakes.persistence import InMemoryUnitOfWork

PAGE = "https://github.com/acme/openplanner/releases/tag/v1.4.1"
INDEX = {
    "lines": [{"line": "1.4", "status": "supported", "until": None}],
    "releases": [
        {
            "version": "1.4.1",
            "url": PAGE,
            "published_at": "2026-12-01T10:00:00Z",
            "notes": "fix(x): y (#12)",
        },
        {"version": "1.4.0-rc.1", "url": PAGE, "notes": 5},
        {"version": "nonsense", "url": PAGE},
        {"version": "1.4.2", "url": "https://elsewhere.example/v1.4.2"},
        "not an object",
    ],
}


def _http(handler: object = None) -> httpx.AsyncClient:
    transport = httpx.MockTransport(handler or (lambda request: httpx.Response(404)))  # type: ignore[arg-type]
    return httpx.AsyncClient(transport=transport)


def _file(tmp_path: Path, data: object = INDEX) -> str:
    path = tmp_path / "release index.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return path.as_uri()


async def test_a_file_lists_its_releases_and_skips_the_ones_it_cannot_trust(
    tmp_path: Path,
) -> None:
    listed = await ReleaseIndex(_http(), _file(tmp_path)).listing()

    assert [(r.version, r.url, r.notes) for r in listed] == [
        (Version(1, 4, 1), PAGE, "fix(x): y (#12)"),
        (Version.parse("1.4.0-rc.1"), PAGE, ""),
    ]
    assert listed[0].published_at == datetime(2026, 12, 1, 10, tzinfo=UTC)
    assert listed[1].published_at is None


async def test_the_support_lines_come_from_the_same_file(tmp_path: Path) -> None:
    lines = await ReleaseIndex(_http(), _file(tmp_path)).support()

    assert lines == (SupportLine("1.4", LineStatus.SUPPORTED, None),)


async def test_an_index_without_lines_or_releases_is_empty_not_an_error(tmp_path: Path) -> None:
    source = ReleaseIndex(_http(), _file(tmp_path, {"releases": "nope"}))

    assert await source.listing() == []
    assert await source.support() is None


async def test_a_missing_file_is_unreachable_and_retryable(tmp_path: Path) -> None:
    source = ReleaseIndex(_http(), (tmp_path / "gone.json").as_uri())

    with pytest.raises(IntegrationError) as refused:
        await source.listing()

    assert (refused.value.code, refused.value.retryable) == ("unreachable", True)


@pytest.mark.parametrize("text", ["not json", "[1, 2]"])
async def test_a_file_that_is_no_index_is_rejected(tmp_path: Path, text: str) -> None:
    with pytest.raises(IntegrationError) as refused:
        await ReleaseIndex(_http(), _file(tmp_path, text)).listing()

    assert refused.value.code == "rejected"


async def test_an_https_location_is_read_with_the_shared_client() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json=INDEX)

    listed = await ReleaseIndex(_http(handler), "https://mirror.example/index.json").listing()

    assert seen == ["https://mirror.example/index.json"]
    assert [r.version for r in listed] == [Version(1, 4, 1), Version.parse("1.4.0-rc.1")]


async def test_an_https_error_is_the_failure_the_other_source_reports() -> None:
    source = ReleaseIndex(_http(lambda r: httpx.Response(503)), "https://mirror.example/i.json")

    with pytest.raises(IntegrationError) as refused:
        await source.listing()

    assert refused.value.code == "server_error"


def _service(settings: Settings, *, lookup: bool = True) -> object:
    return update_service(settings, InMemoryUnitOfWork(), FixedClock(), _http(), lookup=lookup)


def test_the_index_wins_over_the_repository_and_the_page_still_says_it_checks() -> None:
    both = Settings(
        environment="dev",
        update_repository="acme/openplanner",
        update_index_url="file:///app/data/i.json",
    )
    only_index = Settings(environment="dev", update_index_url="file:///app/data/i.json")
    repo = Settings(environment="dev", update_repository="acme/openplanner")

    for settings, source in (
        (both, ReleaseIndex),
        (only_index, ReleaseIndex),
        (repo, GitHubReleases),
    ):
        service = _service(settings)
        assert type(service._releases) is source  # type: ignore[attr-defined]  # noqa: SLF001
        assert service._checking is True  # type: ignore[attr-defined]  # noqa: SLF001
    web = _service(only_index, lookup=False)
    assert web._releases is None  # type: ignore[attr-defined]  # noqa: SLF001
    assert web._checking is True  # type: ignore[attr-defined]  # noqa: SLF001


@pytest.mark.parametrize(
    "value",
    ["https://mirror.example/index.json", "file:///app/data/release-index.json", None, ""],
)
def test_the_setting_accepts_an_https_address_or_an_absolute_file(value: str | None) -> None:
    assert Settings(environment="dev", update_index_url=value).update_index_url == (value or None)


@pytest.mark.parametrize(
    "value",
    [
        "http://mirror.example/i.json",
        "file://relative/i.json",
        "file:///app/../etc/passwd",
        "ftp://x",
    ],
)
def test_the_setting_refuses_anything_else(value: str) -> None:
    with pytest.raises(ValueError, match="UPDATE_INDEX_URL"):
        Settings(environment="dev", update_index_url=value)


async def test_the_notes_of_the_index_are_reduced_like_those_of_github(tmp_path: Path) -> None:
    body = (
        "## What's Changed\n* feat(x): y by @me in https://github.com/a/b/pull/12\n\n"
        "**Full Changelog**: https://x"
    )
    data = {"lines": [], "releases": [{"version": "1.4.1", "url": PAGE, "notes": body}]}

    listed = await ReleaseIndex(_http(), _file(tmp_path, data)).listing()

    assert listed[0].notes == "feat(x): y (#12)"


async def test_an_encoded_parent_segment_in_the_location_is_refused(tmp_path: Path) -> None:
    source = ReleaseIndex(_http(), "file:///app/data/%2e%2e/etc/index.json")

    with pytest.raises(IntegrationError) as refused:
        await source.listing()

    assert refused.value.code == "rejected"


async def test_an_https_answer_is_read_up_to_the_cap_only() -> None:
    reads: list[int] = []

    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(100):
            reads.append(1)
            yield b"x" * 100_000

    handler = lambda request: httpx.Response(200, content=chunks())  # noqa: E731

    with pytest.raises(IntegrationError) as refused:
        await ReleaseIndex(_http(handler), "https://mirror.example/i.json").listing()

    assert refused.value.code == "rejected"  # cut at the cap, no longer JSON
    assert len(reads) < 20  # the cap is 10 chunks of 100 kB: the rest was never read


async def test_an_index_file_with_a_byte_order_mark_is_read(tmp_path: Path) -> None:
    data = {"lines": [], "releases": [{"version": "1.4.1", "url": PAGE, "notes": ""}]}
    path = tmp_path / "index.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(data).encode())

    listed = await ReleaseIndex(_http(), f"file://{path}").listing()

    assert [release.version for release in listed] == [Version.parse("1.4.1")]


async def test_a_large_error_body_is_not_read_beyond_the_cap() -> None:
    reads: list[int] = []

    async def chunks() -> AsyncIterator[bytes]:
        for _ in range(100):
            reads.append(1)
            yield b"x" * 100_000

    handler = lambda request: httpx.Response(503, content=chunks())  # noqa: E731

    with pytest.raises(IntegrationError) as refused:
        await ReleaseIndex(_http(handler), "https://mirror.example/i.json").listing()

    assert refused.value.code == "server_error"
    assert len(reads) < 20  # the cap is 10 chunks of 100 kB
