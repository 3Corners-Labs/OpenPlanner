"""The languages the superuser added to the shipped ones (ADR 0004 §7, step 4b).

Expand only (ADR 0116): one new table, nothing backfilled, dropped or tightened.

* ``languages(code, autonym, enabled)``: a language beyond the shipped ``nl`` and ``en``, with its
  own name for the language switcher and whether visitors are served in it. Its texts are the
  rows of ``global_texts`` with the same locale. No personal data.

The previous image does not know the table and serves the shipped languages only.

Downgrade drops the table; the languages are gone, and their texts in ``global_texts`` stay
unreachable until the language is added again.

Revision ID: 0129
Revises: 0128
Create Date: 2026-12-20 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0129"
down_revision: str | None = "0128"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table."""
    op.create_table(
        "languages",
        sa.Column("code", sa.String(length=8), primary_key=True),
        sa.Column("autonym", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("languages")
