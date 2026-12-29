"""HMS-R069: further roles for one login (public schema only).

``users.extra_roles``: a list of role names next to the main ``role``; empty for everyone until the hospital admin adds
one. Downgrade drops the column: each person keeps the main role only.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0142"
down_revision = "0141"
branch_labels = None
depends_on = None

TABLE = "users"
COLUMN = "extra_roles"


def _state() -> tuple[bool, bool]:
    """(this run is for the public schema, the column exists)."""
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT current_schema()")).scalar() != "public":
        return False, False
    return True, COLUMN in {c["name"] for c in sa.inspect(bind).get_columns(TABLE, schema="public")}


def upgrade() -> None:
    public, exists = _state()
    if public and not exists:
        op.add_column(TABLE, sa.Column(COLUMN, sa.JSON(), nullable=False, server_default="[]"), schema="public")


def downgrade() -> None:
    public, exists = _state()
    if public and exists:
        op.drop_column(TABLE, COLUMN, schema="public")
