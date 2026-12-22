"""The admin pages' answer to the poller of a page that refreshes itself (ADR 0072, ADR 0010).

The key and the empty answer are ``app.web.live``'s; the admin fragment adds the group and
``can()`` the page has.
"""

from fastapi import Request
from starlette.responses import Response

from app.admin.authz import AdminContext, can_function
from app.admin.pages import templates
from app.web.live import Seen, key, unchanged
from app.web.locale import RequestLocale
from app.web.templates import render

__all__ = ["Seen", "fragment", "key"]


def fragment(
    request: Request,
    locale: RequestLocale,
    context: AdminContext,
    name: str,
    seen: str,
    current: str,
    extra: dict[str, object],
) -> Response:
    """Answer the poller: 204 while ``seen`` is ``current``, otherwise the fragment.

    The fragment gets the group and ``can()`` like the page, for its links and actions.
    """
    if (empty := unchanged(seen, current)) is not None:
        return empty
    shared = {"summary": context.group, "can": can_function(context.principal)}
    return render(templates, request, name, locale, {**shared, **extra})
