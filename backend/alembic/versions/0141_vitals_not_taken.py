"""HMS-R037: why a vital was not taken (tenant schemas only).

``vitals.not_taken``: {vital: reason} for the vitals the nurse could not take; NULL for every earlier record.
Downgrade drops the column and with it the recorded reasons.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0141"
down_revision = "0140"
branch_labels = None
depends_on = None

TABLE = "vitals"
COLUMN = "not_taken"


def _state() -> tuple[bool, bool]:
    """(the table is in this schema, the column exists)."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table(TABLE, schema=schema):
        return False, False
    return True, COLUMN in {c["name"] for c in inspector.get_columns(TABLE, schema=schema)}


def upgrade() -> None:
    present, exists = _state()
    if present and not exists:
        op.add_column(TABLE, sa.Column(COLUMN, sa.JSON(), nullable=True))


def downgrade() -> None:
    present, exists = _state()
    if present and exists:
        op.drop_column(TABLE, COLUMN)
