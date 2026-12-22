"""The one mapping of a closure row, its notices and its image to the domain ``Closure``."""

from collections.abc import Sequence

from app.adapters.db.contact_json import contacts_block
from app.adapters.db.models import ClosureNoticeRow, ClosureRow
from app.domain.closure import Closure
from app.domain.images import PageImage


def closure_from_row(
    row: ClosureRow, notices: Sequence[ClosureNoticeRow], image: PageImage | None
) -> Closure:
    """Map a closure row with its notices, headings, copy of the contact block and image."""
    return Closure(
        id=row.id,
        group_id=row.group_id,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        notices={n.locale: n.text for n in notices},
        created_at=row.created_at,
        headings={n.locale: n.heading for n in notices if n.heading},
        contacts=contacts_block(row.contacts) if row.contacts else None,
        image=image,
    )
