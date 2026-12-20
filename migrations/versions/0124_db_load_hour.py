"""The write transactions per hour and process (ADR 0036 point 4).

Expand only (ADR 0116): one new table, nothing existing is touched. The previous image never reads
or writes it, so it keeps working on this schema and a restore into it loses nothing it knew.

* ``db_load_hour``: one row per hour and process (``web``, ``worker``): how many write transactions
  finished, how many gave up on the write lock, the time they waited for it (sum and longest) and
  how long they held it, as a JSON list of counts per duration bucket. Counts and milliseconds
  only; no booking, person or statement. System status reads it to show the triggers of ADR 0036;
  the worker deletes rows older than ``load_retention_days``.

Downgrade drops the table. Nothing depends on it: the measurements start again.

Revision ID: 0124
Revises: 0123
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.adapters.db.types import UTCDateTime

revision: str = "0124"
down_revision: str | None = "0123"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table of hourly write-transaction counts."""
    op.create_table(
        "db_load_hour",
        sa.Column("hour", UTCDateTime(), primary_key=True),
        sa.Column("service", sa.String(length=16), primary_key=True),
        sa.Column("writes", sa.Integer(), nullable=False),
        sa.Column("busy", sa.Integer(), nullable=False),
        sa.Column("wait_ms_total", sa.Integer(), nullable=False),
        sa.Column("wait_ms_max", sa.Integer(), nullable=False),
        sa.Column("buckets", sa.Text(), nullable=False),
    )


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("db_load_hour")
