"""HMS-R036: birth dates worked out from an age are marked as estimated (tenant schemas only).

``patients.dob_estimated``: true when the desk was given an age and HMS worked out the birth date. Patients already
registered keep false; nothing about them changes. Downgrade drops the column and keeps the dates.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0140"
down_revision = "0139"
branch_labels = None
depends_on = None

TABLE = "patients"
COLUMN = "dob_estimated"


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
        op.add_column(TABLE, sa.Column(COLUMN, sa.Boolean(), nullable=False, server_default=sa.text("false")))


def downgrade() -> None:
    present, exists = _state()
    if present and exists:
        op.drop_column(TABLE, COLUMN)
