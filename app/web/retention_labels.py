"""How long personal data is kept, as participants read it (ADR 0149).

The booking form, the widget and the call page each promise when personal data is deleted. They
all name the organisation's own period, and take its words from here.
"""

from app.i18n import BoundGettext


def deletion_period(hours: int, _: BoundGettext) -> str:
    """Return ``1 uur`` or ``24 uur``: the ``{period}`` of a sentence about the deletion."""
    return _("privacy.period.one" if hours == 1 else "privacy.period.many", count=hours)
