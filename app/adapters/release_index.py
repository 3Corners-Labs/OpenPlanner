"""``ReleaseSource`` on a release index that is not GitHub (ADR 0116 point 11).

A host without a route to GitHub reads the release index of the bundle it was given
(``index.json``, signed with the release and checked by the installer or the updater before the
file is put in place) from ``UPDATE_INDEX_URL``: an ``https://`` address, or a ``file://`` path on
the worker's volume. The index has the shape of ``support.json`` (its ``lines``) and a ``releases``
list; the page of each release must be this repository's GitHub release page, like in the listing
``GitHubReleases`` reads, so nothing that comes out of the file is a link to anywhere else.

    {"lines": [{"line": "1.4", "status": "supported", "until": null}],
     "releases": [{"version": "1.4.1", "url": "https://github.com/o/r/releases/tag/v1.4.1",
                   "published_at": "2026-12-01T10:00:00Z", "notes": "fix(x): y (#12)"}]}
"""

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx
import structlog

from app.adapters.webex_auth import http_failure
from app.domain.errors import DomainError
from app.domain.ports import IntegrationError
from app.domain.update_policy import parse_support
from app.domain.updates import ListedRelease, SupportLine, Version, parse_moment, plain_notes

log = structlog.get_logger()

INDEX_BYTES = 1_000_000
"""At most this much of an index is read; a larger one fails to parse and is rejected (fixed)."""


class ReleaseIndex:
    """Lists the releases of an ``index.json`` at ``location``.

    Args:
        http: Shared HTTP client, used for an ``https://`` location.
        location: ``https://…`` or ``file:///…`` (validated by the settings).
    """

    def __init__(self, http: httpx.AsyncClient, location: str) -> None:
        """Store the collaborators."""
        self._http = http
        self._location = location

    async def listing(self) -> list[ListedRelease]:
        """Return the releases of the index; empty when it lists none.

        Raises:
            IntegrationError: ``unreachable`` (no file, no answer) or ``rejected`` (not an index).
        """
        data = await self._read()
        releases = data.get("releases")
        if not isinstance(releases, list):
            log.warning("updates.release_ignored", reason="not_a_list")
            return []
        return [found for item in releases if (found := _release(item)) is not None]

    async def support(self) -> tuple[SupportLine, ...] | None:
        """Return the lines of the index; ``None`` when it has none that parse.

        Raises:
            IntegrationError: as ``listing`` does.
        """
        data = await self._read()
        try:
            return tuple(parse_support(json.dumps(data)))
        except ValueError:
            log.warning("updates.support_ignored", reason="not_a_support_index")
            return None

    async def _read(self) -> dict[str, Any]:
        """Return the parsed index.

        Raises:
            IntegrationError: As ``listing`` does.
        """
        text = await (self._file() if self._location.startswith("file:") else self._download())
        try:
            data = json.loads(text)
        except ValueError as exc:
            log.warning("updates.release_ignored", reason="not_json")
            raise IntegrationError("rejected", retryable=False) from exc
        if not isinstance(data, dict):
            raise IntegrationError("rejected", retryable=False)
        return data

    async def _file(self) -> str:
        """Return the text of the file the location names."""
        path = Path(unquote(urlsplit(self._location).path))
        if ".." in path.parts:
            raise IntegrationError("rejected", retryable=False)
        try:
            raw = await asyncio.to_thread(_read_capped, path)
        except OSError as exc:
            log.warning("integration.unreachable", error=type(exc).__name__)
            raise IntegrationError("unreachable", retryable=True) from exc
        return raw

    async def _download(self) -> str:
        """Return the text the https location answers."""
        try:
            async with self._http.stream("GET", self._location) as response:
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > INDEX_BYTES:  # stop reading: the cap bounds memory and time
                        break
                if response.status_code != 200:
                    # Only what was read (at most the cap) goes on to the failure mapping.
                    raise http_failure(
                        httpx.Response(
                            response.status_code,
                            content=bytes(body[:INDEX_BYTES]),
                            headers={"trackingid": response.headers.get("trackingid", "")},
                            request=response.request,
                        )
                    )
        except httpx.HTTPError as exc:
            log.warning("integration.unreachable", error=type(exc).__name__)
            raise IntegrationError("unreachable", retryable=True) from exc
        return bytes(body[:INDEX_BYTES]).decode("utf-8-sig", errors="replace")


def _read_capped(path: Path) -> str:
    """Read at most ``INDEX_BYTES`` of ``path`` as text."""
    with path.open("rb") as handle:
        return handle.read(INDEX_BYTES).decode("utf-8-sig", errors="replace")


def _release(item: object) -> ListedRelease | None:
    """Return one release of the index, if it is a usable one."""
    if not isinstance(item, dict):
        return None
    tag, page, notes = item.get("version"), item.get("url"), item.get("notes")
    version = Version.parse(tag) if isinstance(tag, str) else None
    if version is None or not isinstance(page, str):
        log.warning("updates.release_ignored", reason="not_a_version")
        return None
    try:
        return ListedRelease(
            version,
            page,
            parse_moment(item.get("published_at")),
            plain_notes(notes if isinstance(notes, str) else ""),
        )
    except DomainError:
        log.warning("updates.release_ignored", reason="foreign_page")
        return None
