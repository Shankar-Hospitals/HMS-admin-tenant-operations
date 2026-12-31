"""HMS-R043: must a patient have paid before the doctor calls them in? (BD-06; tenant schemas only)

``departments.payment_rule``: ``off``, ``warn`` (the doctor is told, the default) or ``block``.
Downgrade drops the column and with it each department's choice.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0144"
down_revision = "0143"
branch_labels = None
depends_on = None

TABLE = "departments"
COLUMN = "payment_rule"
CHECK = "ck_departments_payment_rule"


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
        op.add_column(TABLE, sa.Column(COLUMN, sa.String(10), nullable=False, server_default="warn"))
        op.create_check_constraint(CHECK, TABLE, "payment_rule IN ('off', 'warn', 'block')")


def downgrade() -> None:
    present, exists = _state()
    if present and exists:
        op.drop_constraint(CHECK, TABLE, type_="check")
        op.drop_column(TABLE, COLUMN)
