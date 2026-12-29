"""The account that holds a trial call (ADR 0164).

An organisation may hold its trial calls on an account of their own. The meeting must be deleted
under the account that made it, also after the setting changed, so the booking remembers it.

Expand only (ADR 0116): one nullable column without a default, nothing dropped or tightened.

* ``bookings.trial_host_email``: the organisation's trial account, NULL for a trial call held by
  the group's own host, as every trial call before this step was. It is an account of the
  organisation, not personal data of the participant.

The previous image never reads the column: a trial call that is open on the trial account while
an installation goes back is asked to be deleted under the group's host, which the platform
refuses; the empty meeting then ends at its planned time.

Downgrade drops the column.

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
    """Add the account of the trial call."""
    with op.batch_alter_table("bookings") as batch:
        batch.add_column(sa.Column("trial_host_email", sa.String(length=254), nullable=True))


def downgrade() -> None:
    """Drop the account of the trial call."""
    with op.batch_alter_table("bookings") as batch:
        batch.drop_column("trial_host_email")
