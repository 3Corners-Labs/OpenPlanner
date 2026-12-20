"""A replaced platform suffix is remembered while accounts carry it (ADR 0106 point 10).

Expand only (ADR 0116): one new table, nothing backfilled, dropped or tightened.

* ``retired_login_suffixes``: the platform suffixes (``bundled_idp_login_suffix``) the setting
  once had, while an account of the bundled provider still carries them. A suffix stays reserved
  and routed to the platform provider until none does; the worker then forgets it.

A domain name of the platform, not personal data. The previous image does not know the table:
it keeps routing only the current suffix, as it did, and the rows wait for the next image.

Downgrade drops the table; a replaced suffix is then forgotten and its accounts route as an
organisation login until the setting is put back.

Revision ID: 0128
Revises: 0124
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0128"
down_revision: str | None = "0124"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ``retired_login_suffixes``."""
    op.create_table(
        "retired_login_suffixes",
        sa.Column("suffix", sa.String(length=190), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("suffix", name=op.f("pk_retired_login_suffixes")),
    )


def downgrade() -> None:
    """Drop ``retired_login_suffixes``."""
    op.drop_table("retired_login_suffixes")
