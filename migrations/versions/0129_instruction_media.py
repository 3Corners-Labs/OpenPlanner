"""The instruction of the test call: video, captions and transcript per organisation (ADR 0136).

Expand only (ADR 0116): one new table, nothing existing is touched. The previous image never reads
or writes it, so it keeps working on this schema and a restore into it loses nothing it knew.

* ``organisation_instruction``: one row per organisation, language and kind (``video``,
  ``captions``, ``transcript``): the file's bytes, its type and a content digest that names it in
  the page's address. Files of an organisation, no personal data; they go with the organisation.

Downgrade drops the table: the instruction is uploaded again.

Revision ID: 0129
Revises: 0128
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0129"
down_revision: str | None = "0128"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table of instruction files."""
    op.create_table(
        "organisation_instruction",
        sa.Column("organisation_id", sa.Integer(), nullable=False),
        sa.Column("locale", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("media_type", sa.String(length=40), nullable=False),
        sa.Column("digest", sa.String(length=16), nullable=False),
        sa.Column("data", sa.LargeBinary(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('video', 'captions', 'transcript')",
            name=op.f("ck_organisation_instruction_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["organisation_id"],
            ["organisations.id"],
            name=op.f("fk_organisation_instruction_organisation_id_organisations"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "organisation_id", "locale", "kind", name=op.f("pk_organisation_instruction")
        ),
    )


def downgrade() -> None:
    """Drop the table."""
    op.drop_table("organisation_instruction")
