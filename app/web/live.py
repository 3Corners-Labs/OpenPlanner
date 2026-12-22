"""Shared plumbing of the pages that refresh themselves (ADR 0072, ADR 0010).

A page marks a region ``data-live`` and holds one ``data-live-fragment`` that names its poll
URL; ``static/live-region.js`` asks that URL every ``data-poll-seconds`` and swaps the answer
in. The server compares the ``seen`` key the page sends with the key of what it would render
and answers ``204`` while they are the same, so a quiet page costs one empty response. The
admin pages (``app.admin.live``) and the participant pages (``app.api.participant``) build on
this.
"""

import hashlib
from typing import Annotated

from fastapi import Query
from starlette.responses import Response

Seen = Annotated[str, Query(max_length=64)]
"""The key of the fragment the page shows; the server answers 204 while it is current."""


def key(*parts: object) -> str:
    """Return a short digest of what the fragment shows, so the poller can ask "still this?"."""
    return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]


def unchanged(seen: str, current: str) -> Response | None:
    """Return the empty answer while the page shows ``current``, else ``None``."""
    if current == seen:
        return Response(status_code=204, headers={"cache-control": "no-store"})
    return None
