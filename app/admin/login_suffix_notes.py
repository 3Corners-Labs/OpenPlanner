"""The note on the platform login suffix: what a change does and who still carries a replaced one.

ADR 0106 point 10: a changed suffix affects new accounts only, and a replaced suffix keeps routing
to the platform provider until no account carries it. The settings page shows the note under the
row; it holds suffixes and counts, never a name.
"""

from fastapi import Request

from app.web.locale import RequestLocale


async def suffix_notes(request: Request, locale: RequestLocale) -> tuple[str, ...]:
    """Return the lines under the suffix row: the rule, then one line per replaced suffix.

    A count is ``unknown`` while the provider's directory cannot answer, never 0.
    """
    _ = locale.gettext
    notes = [_("admin.settings.suffix.new_only")]
    for use in await request.app.state.staff_directory_service.retired_suffixes():
        count = _("admin.settings.suffix.unknown") if use.accounts is None else use.accounts
        notes.append(_("admin.settings.suffix.carried", suffix=use.suffix, count=count))
    return tuple(notes)
