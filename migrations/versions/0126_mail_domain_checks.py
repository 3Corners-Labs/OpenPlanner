"""The latest DNS verdicts of the sender domains (ADR 0073 step 2).

``mail_domain_checks`` holds one row per sender domain and DKIM selector: the three verdicts of
SPF, DKIM and DMARC and the time of the last look-up, so the worker can tell that a verdict got
worse. No record text and no personal data. The downgrade drops the table; the next round of
the worker starts from a new baseline. Revises 0125. Open PRs also claim numbers, so recheck the
head before merging.

Revision ID: 0126
Revises: 0125
Create Date: 2026-12-19 17:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0126"
down_revision: str | None = "0125"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ``mail_domain_checks``."""
    op.create_table(
        "mail_domain_checks",
        sa.Column("domain", sa.String(length=253), nullable=False),
        sa.Column("selector", sa.String(length=253), server_default=sa.text("''"), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("spf", sa.String(length=16), nullable=False),
        sa.Column("dkim", sa.String(length=16), nullable=False),
        sa.Column("dmarc", sa.String(length=16), nullable=False),
        sa.PrimaryKeyConstraint("domain", "selector", name=op.f("pk_mail_domain_checks")),
    )


def downgrade() -> None:
    """Drop ``mail_domain_checks``."""
    op.drop_table("mail_domain_checks")
