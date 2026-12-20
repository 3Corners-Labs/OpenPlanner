"""The platform's own texts, one per key and locale (ADR 0004 §4, §7).

Expand only (ADR 0116): one new table, nothing backfilled, dropped or tightened.

* ``global_texts(locale, key, text)``: the superuser's wording of a catalogue key in one
  locale, below an organisation's own text and above the shipped catalogue. Plain text, at most
  2000 characters, with exactly the placeholders of the shipped Dutch text; no personal data.

The previous image does not know the table and never reads it, so it shows the shipped texts
until the new image runs.

Downgrade drops the table; the shipped texts apply again and what the superuser wrote is lost.

Revision ID: 0125
Revises: 0124
Create Date: 2026-12-20 09:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0125"
down_revision: str | None = "0124"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table."""
    op.create_table(
        "global_texts",
        sa.Column("locale", sa.String(length=8), primary_key=True),
        sa.Column("key", sa.String(length=128), primary_key=True),
        sa.Column("text", sa.String(length=2000), nullable=False),
    )


def downgrade() -> None:
    """Drop the table; the shipped texts apply again."""
    op.drop_table("global_texts")
