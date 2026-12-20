"""The progress of long data migrations (ADR 0116 point 8).

Expand only (ADR 0116): one new table, nothing backfilled, dropped or tightened.

* ``data_migrations``: one row per data step that the worker runs in batches after a schema
  step (name, state, rows done and in total, the code of the last failure, when it started and
  ended). Counts and a code only; no personal data. The expand migration that introduces a step
  registers its row (``migrations/data_migration_guard.py``); this one has none to register.

The previous image does not know the table and never reads it. Downgrade drops it; an unfinished
data step goes with it, and the expand migration that introduced the step registers it again when
it runs, so the step starts from its first batch, which is safe because a batch is idempotent.

Revision ID: 0126
Revises: 0125
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.adapters.db.types import UTCDateTime

revision: str = "0126"
down_revision: str | None = "0125"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table."""
    op.create_table(
        "data_migrations",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("state", sa.String(16), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("done", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("total", sa.Integer(), nullable=True),
        sa.Column("error", sa.String(64), nullable=False, server_default=sa.text("''")),
        sa.Column("started_at", UTCDateTime(), nullable=True),
        sa.Column("finished_at", UTCDateTime(), nullable=True),
        sa.Column("updated_at", UTCDateTime(), nullable=True),
        sa.CheckConstraint(
            "state IN ('pending', 'done', 'failed')", name=op.f("ck_data_migrations_state")
        ),
    )


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("data_migrations")
