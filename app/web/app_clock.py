"""The application's clock, as a route reaches it through the request (ADR 0005).

One home for reading ``app.state.clock``, so a route module needs no private copy of it.
"""

from fastapi import Request

from app.domain.ports import Clock


def app_clock(request: Request) -> Clock:
    """Return the clock the application was started with."""
    clock: Clock = request.app.state.clock
    return clock
