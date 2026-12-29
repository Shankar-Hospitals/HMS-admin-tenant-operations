"""HMS-R035: which consultation screen each doctor works with (tenant schemas only).

``doctors.consultation_layout``: ``classic`` (the screen used until now, the default for everyone) or ``notes_first``.
Downgrade drops the column; every doctor is then back on the classic screen.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0139"
down_revision = "0138"
branch_labels = None
depends_on = None

TABLE = "doctors"
COLUMN = "consultation_layout"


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
        op.add_column(TABLE, sa.Column(COLUMN, sa.String(20), nullable=False, server_default="classic"))


def downgrade() -> None:
    present, exists = _state()
    if present and exists:
        op.drop_column(TABLE, COLUMN)
