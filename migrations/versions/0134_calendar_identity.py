"""One calendar event per participant's appointment across moves (RFC 5545 UID and SEQUENCE).

A move stores a new booking. The participant's calendar file named its event after the booking's
own id, so every move added an event and a cancellation removed only the last one. These two
columns let the booking that replaces another keep the event and raise its revision.

Expand only (ADR 0116): two columns on ``bookings``, nothing dropped or tightened.

* ``bookings.calendar_origin_id``: nullable, no default and no foreign key (a plain ALTER on the
  large table, as for ``flow_id``). The booking whose id names the event; NULL is the booking
  itself. NULL for every booking before this step, so each keeps the event it was sent: a
  booking moved before this step stays the separate event it already was, and nothing is
  repaired or sent for it.
* ``bookings.calendar_sequence``: integer, ``server_default 0``, so existing rows read 0 (the
  revision every file had) without a rewrite, and rows the previous image inserts get 0 too.

Neither column holds personal data. The previous image never reads them: it keeps naming the
event after the booking's own id, as before.

Downgrade drops both columns. A booking moved under this schema then names its event after its
own id again, as the previous image did; nothing is sent because of the downgrade.

Revision ID: 0134
Revises: 0133
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0134"
down_revision: str | None = "0133"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the event's origin and its revision."""
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("calendar_origin_id", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column(
                "calendar_sequence", sa.Integer(), nullable=False, server_default=sa.text("0")
            )
        )


def downgrade() -> None:
    """Drop both columns."""
    with op.batch_alter_table("bookings") as batch:
        batch.drop_column("calendar_sequence")
        batch.drop_column("calendar_origin_id")
