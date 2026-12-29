"""Heavy changes that wait for approval (ADR 0162 step 4).

Expand only (ADR 0116): one new table. The previous image does not know it and lets a heavy
change through at once, as it did.

Downgrade drops the table: a change that waited is proposed again.

Revision ID: 0138
Revises: 0137
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0138"
down_revision: str | None = "0137"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table of the held changes."""
    op.create_table(
        "held_changes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("organisation", sa.String(length=63), nullable=True),
        sa.Column("mode", sa.String(length=20), nullable=False),
        sa.Column("wait_hours", sa.Integer(), nullable=False),
        sa.Column("proposer", sa.String(length=255), nullable=False),
        sa.Column("proposed_at", sa.DateTime(), nullable=False),
        sa.Column("salt", sa.String(length=64), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("told", sa.Text(), nullable=False, server_default=""),
        sa.Column("told_at", sa.DateTime(), nullable=True),
        sa.Column("tries", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tell_at", sa.DateTime(), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("claimed_at", sa.DateTime(), nullable=True),
        sa.Column("closed_at", sa.DateTime(), nullable=True),
        sa.Column("request_nonce", sa.LargeBinary(), nullable=True),
        sa.Column("request_ciphertext", sa.LargeBinary(), nullable=True),
        sa.CheckConstraint(
            "mode IN ('two_people', 'one_administrator')", name=op.f("ck_held_changes_mode")
        ),
        sa.CheckConstraint(
            "state IN ('waiting', 'approved', 'carrying_out', 'carried_out', 'interrupted', "
            "'stopped', 'lapsed')",
            name=op.f("ck_held_changes_state"),
        ),
        sa.UniqueConstraint("token_hash", name=op.f("uq_held_changes_token_hash")),
    )


def downgrade() -> None:
    """Drop the table, and what waited with it."""
    op.drop_table("held_changes")
