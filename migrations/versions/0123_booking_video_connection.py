"""A booking records whose Webex connection made its meetings (ADR 0131 point 5).

Expand only (ADR 0116): one nullable column, nothing backfilled, dropped or tightened.

* ``bookings.video_connection``: the id of the organisation whose own Webex connection made
  the booking's meeting and trial call; NULL is the installation's Service App. Every booking
  that exists has its meetings at the installation, so NULL is what it is already.

The column names a connection, not a person, so the purge leaves it (``app.domain.privacy``).
It is a plain integer, not a foreign key: a booking is deleted with its organisation anyway,
and the value is read only together with the meeting ids it explains.

The previous image does not know the column and never writes it, so a booking it gives a
meeting keeps NULL: the installation's, which is the connection that image uses.

Downgrade drops the column; the meetings an organisation's connection made are then read as
the installation's, so a rollback after an organisation connected leaves those meetings to be
deleted at that organisation's Webex by hand.

Revision ID: 0123
Revises: 0122
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0123"
down_revision: str | None = "0122"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the nullable column; every existing booking keeps the installation's (NULL)."""
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("video_connection", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Drop the column."""
    with op.batch_alter_table("bookings") as batch:
        batch.drop_column("video_connection")
