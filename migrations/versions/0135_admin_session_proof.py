"""When a staff member last really logged in on request (ADR 0158).

Expand only (ADR 0116): ``admin_sessions.proven_at``, nullable, no default. NULL reads as "no
such login yet", which is right for every existing session. The previous image neither reads nor
writes it. Staff data, no personal data of a participant.

Downgrade drops the column; a person over the limit then logs in as before.

Revision ID: 0135
Revises: 0134
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0135"
down_revision: str | None = "0134"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the moment of the last real login."""
    with op.batch_alter_table("admin_sessions") as batch:
        batch.add_column(sa.Column("proven_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Drop it."""
    with op.batch_alter_table("admin_sessions") as batch:
        batch.drop_column("proven_at")
