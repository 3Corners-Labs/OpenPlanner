"""Answering a request for a part of a file held in memory (HTTP range requests, RFC 9110 §14).

Browsers play a video only from a server that answers ``Range`` with ``206``: Safari refuses
to play without it, and every browser needs it to seek. This module is the one home of that
answer for a file the application holds as bytes. Only a single range is served; a request for
several, or one the server does not understand, gets the whole file, which the standard allows.
"""

import re
from collections.abc import Awaitable, Callable
from typing import Literal

from starlette.requests import Request
from starlette.responses import Response

_RANGE = re.compile(r"^bytes=(\d{0,18})-(\d{0,18})$")
CHUNK = 2_000_000
"""The most one ``206`` answer carries; a player asks for the next part (RFC 9110 §15.3.7)."""


def byte_range(header: str | None, size: int) -> tuple[int, int] | Literal[False] | None:
    """Return the inclusive ``(first, last)`` a ``Range`` header asks for within ``size`` bytes.

    Returns:
        The pair for a satisfiable single range; ``None`` when the header is absent, malformed
        or asks for several ranges (the whole file is then served); ``False`` when the range
        lies outside the file (``416``).
    """
    match = _RANGE.match(header.strip()) if header else None
    if match is None or not (match[1] or match[2]):
        return None
    if not match[1]:  # the last n bytes
        length = int(match[2])
        return False if length == 0 else (max(size - length, 0), size - 1)
    first = int(match[1])
    if match[2] and int(match[2]) < first:  # not a valid range spec: ignored, the whole file
        return None
    if first >= size:
        return False
    return first, min(int(match[2]), size - 1) if match[2] else size - 1


async def ranged_response(
    request: Request,
    size: int,
    media_type: str,
    headers: dict[str, str],
    read: Callable[[int, int], Awaitable[bytes]],
) -> Response:
    """Answer for a file of ``size`` bytes: whole, or ``206`` for the range the request asks.

    ``read(first, last)`` returns bytes ``first`` to ``last`` (inclusive) of the file, so a store
    that can read a part of a file never has to load all of it for one range. A single range is
    cut to ``CHUNK`` bytes, so ``bytes=0-`` does not read the whole file; a ``HEAD`` reads none.
    A store that returns other bytes than asked (the file changed meanwhile) gets a ``503``.
    """
    base = {**headers, "accept-ranges": "bytes"}
    requested = byte_range(request.headers.get("range"), size)
    if requested is False:
        return Response(status_code=416, headers={**base, "content-range": f"bytes */{size}"})
    if requested is None:
        first, last, status, extra = 0, size - 1, 200, {}
    else:
        first, last = requested
        last = min(last, first + CHUNK - 1)
        status, extra = 206, {"content-range": f"bytes {first}-{last}/{size}"}
    headers = {**base, **extra, "content-type": media_type}
    if request.method == "HEAD":
        return Response(
            status_code=status, headers={**headers, "content-length": str(last - first + 1)}
        )
    data = await read(first, last)
    if len(data) != last - first + 1:
        return Response(status_code=503, headers={"retry-after": "1"})
    return Response(data, status_code=status, media_type=media_type, headers={**base, **extra})
