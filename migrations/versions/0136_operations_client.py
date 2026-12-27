"""An API client without an organisation: the operations client (ADR 0159).

Expand only (ADR 0116): ``api_clients.organisation_id`` becomes nullable; no row changes. The
previous image joins clients with their organisation, so it does not see one without and leaves
it alone.

Downgrade removes the clients without an organisation, with their tokens: the older schema has no
place for them. The next start of a newer version registers the operations client again from the
environment.

Revision ID: 0136
Revises: 0135
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0136"
down_revision: str | None = "0135"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Let a client belong to no organisation."""
    with op.batch_alter_table("api_clients") as batch:
        batch.alter_column("organisation_id", existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    """Remove the clients without an organisation, then require one again."""
    # Tokens first: SQLite runs migrations with foreign keys off, so nothing cascades.
    op.execute(
        "DELETE FROM api_access_tokens WHERE client_pk IN "
        "(SELECT id FROM api_clients WHERE organisation_id IS NULL)"
    )
    op.execute("DELETE FROM api_clients WHERE organisation_id IS NULL")
    with op.batch_alter_table("api_clients") as batch:
        batch.alter_column("organisation_id", existing_type=sa.Integer(), nullable=False)
