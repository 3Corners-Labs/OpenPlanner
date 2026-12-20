"""The prefix and the record of what OpenPlanner made in a contact center (ADR 0132 step 2).

Expand only (ADR 0116): two new tables, nothing existing is touched or backfilled. The previous
image never reads or writes them, so it keeps working on this schema; an organisation without a
row plans with the default prefix, as that image does.

* ``contact_center_provisioning``: one row per organisation that chose a prefix or applied a
  plan; ``prefix`` is unique over all organisations (the overlap check of ADR 0132 refuses more
  than that in the service).
* ``contact_center_objects``: one row per object *Apply* made at the platform, with its kind,
  name and the platform's id, unique per organisation, kind and id. Only a recorded object is
  ever removed (step 4).

Neither holds personal data. Both go with their organisation (``ON DELETE CASCADE``).

Downgrade drops both tables: the objects stay at the platform, and OpenPlanner then no longer
knows it made them, so step 4 could not remove them; they are removed in Control Hub by hand.

Revision ID: 0124
Revises: 0123
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from app.adapters.db.types import UTCDateTime

revision: str = "0124"
down_revision: str | None = "0123"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the two tables."""
    op.create_table(
        "contact_center_provisioning",
        sa.Column(
            "organisation_id",
            sa.Integer(),
            sa.ForeignKey(
                "organisations.id",
                ondelete="CASCADE",
                name=op.f("fk_contact_center_provisioning_organisation_id_organisations"),
            ),
            primary_key=True,
        ),
        sa.Column("prefix", sa.String(length=20), nullable=False),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint("prefix", name=op.f("uq_contact_center_provisioning_prefix")),
    )
    op.create_table(
        "contact_center_objects",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "organisation_id",
            sa.Integer(),
            sa.ForeignKey(
                "organisations.id",
                ondelete="CASCADE",
                name=op.f("fk_contact_center_objects_organisation_id_organisations"),
            ),
            nullable=False,
        ),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("platform_id", sa.String(length=200), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.UniqueConstraint(
            "organisation_id",
            "kind",
            "platform_id",
            name=op.f("uq_contact_center_objects_organisation_id_kind_platform_id"),
        ),
    )
    op.create_index(
        op.f("ix_contact_center_objects_organisation_id"),
        "contact_center_objects",
        ["organisation_id"],
    )


def downgrade() -> None:
    """Drop both tables."""
    op.drop_index(
        op.f("ix_contact_center_objects_organisation_id"), table_name="contact_center_objects"
    )
    op.drop_table("contact_center_objects")
    op.drop_table("contact_center_provisioning")
