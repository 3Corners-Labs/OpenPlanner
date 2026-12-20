"""A video flow may choose its own client, option and task kind (ADR 0123 step 12).

Expand only (ADR 0116): three nullable, checked columns; nothing is backfilled, dropped or
tightened.

* ``flow_revisions.join_client``: how a participant of the flow joins the call (``browser``,
  ``choice`` or ``embedded``).
* ``flow_revisions.embedded_call_webex_option``: what the call page offers next to the call
  (``hidden``, ``on_failure`` or ``always``).
* ``flow_revisions.task_kind``: which kind of contact-center task a request of the flow becomes
  (``form`` or ``conversation``).

NULL means "as the service" for every one of them, so after the upgrade every revision acts as
before. A revision is immutable once published, so a request keeps the values of the revision it
was made under.

The previous image does not know the columns: it reads a revision without them and acts on the
service's values, as it did. A flow that chose ``embedded`` or ``conversation`` of its own then
gives its participants the service's client and task kind until the image is upgraded again,
which is what the flow said before it chose; nothing is lost or misread.

Downgrade drops the three columns; a flow's own choices are lost and every flow acts as its
service again.

Revision ID: 0131
Revises: 0129
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0131"
down_revision: str | None = "0129"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CHECKS = {
    "join_client": "join_client IS NULL OR join_client IN ('browser', 'choice', 'embedded')",
    "embedded_call_webex_option": (
        "embedded_call_webex_option IS NULL"
        " OR embedded_call_webex_option IN ('hidden', 'on_failure', 'always')"
    ),
    "task_kind": "task_kind IS NULL OR task_kind IN ('form', 'conversation')",
}
"""Each new column with the check of its values."""


def upgrade() -> None:
    """Add the three columns of a flow's own choices of the call, each with its check."""
    with op.batch_alter_table("flow_revisions") as batch:
        for name, check in CHECKS.items():
            batch.add_column(sa.Column(name, sa.String(length=16)))
            batch.create_check_constraint(op.f(f"ck_flow_revisions_{name}"), check)


def downgrade() -> None:
    """Drop the three columns and their checks: every flow acts as its service again."""
    with op.batch_alter_table("flow_revisions") as batch:
        for name in reversed(tuple(CHECKS)):
            batch.drop_constraint(op.f(f"ck_flow_revisions_{name}"), type_="check")
            batch.drop_column(name)
