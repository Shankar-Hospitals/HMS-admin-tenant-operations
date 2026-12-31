"""HMS-R042: money to give back on a bill that stays open (tenant schemas only).

``invoices.refund_due``: what the patient paid too much when the desk moved them to a cheaper doctor. Until now the desk
said it once and only the audit log kept it. A credit note brings it down. Existing bills start at 0.
Downgrade drops the column and with it the amounts still to be returned.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0143"
down_revision = "0142"
branch_labels = None
depends_on = None

TABLE = "invoices"
COLUMN = "refund_due"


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
        op.add_column(TABLE, sa.Column(COLUMN, sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")))


def downgrade() -> None:
    present, exists = _state()
    if present and exists:
        op.drop_column(TABLE, COLUMN)
