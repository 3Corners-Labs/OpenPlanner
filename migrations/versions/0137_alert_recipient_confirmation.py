"""When a recipient of the alerts was asked and confirmed (ADR 0162 step 2).

Expand only (ADR 0116): three nullable columns on ``alert_targets``. Every stored target starts
unconfirmed; it keeps getting the alerts. The previous image does not name the columns, so a
target it adds is unconfirmed as well.

Downgrade drops them: a newer version asks the recipients anew.

Revision ID: 0137
Revises: 0136
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0137"
down_revision: str | None = "0136"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add when a target was asked and confirmed, and the hash of its open question."""
    op.add_column("alert_targets", sa.Column("confirmed_at", sa.DateTime(), nullable=True))
    op.add_column("alert_targets", sa.Column("asked_at", sa.DateTime(), nullable=True))
    op.add_column("alert_targets", sa.Column("question_hash", sa.String(length=64), nullable=True))


def downgrade() -> None:
    """Forget who confirmed."""
    with op.batch_alter_table("alert_targets") as batch:
        batch.drop_column("question_hash")
        batch.drop_column("asked_at")
        batch.drop_column("confirmed_at")
