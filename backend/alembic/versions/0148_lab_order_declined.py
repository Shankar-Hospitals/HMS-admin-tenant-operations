"""HMS-R070: a lab order that the patient does not want (tenant schemas only).

``lab_orders.cancelled_at``, ``cancelled_by`` and ``cancel_reason``; NULL for every earlier order. Downgrade drops the
columns and puts declined orders back to ``ordered``; the audit log keeps who recorded it and why.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0148"
down_revision = "0147"
branch_labels = None
depends_on = None

TABLE = "lab_orders"


def _columns() -> list[sa.Column]:
    return [sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cancelled_by", sa.Uuid(), nullable=True),
            sa.Column("cancel_reason", sa.String(500), nullable=True)]


def _present() -> set[str] | None:
    """The table's columns, or None when this run is not for a hospital's schema."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table(TABLE, schema=schema):
        return None
    return {c["name"] for c in inspector.get_columns(TABLE, schema=schema)}


def upgrade() -> None:
    present = _present()
    if present is None:
        return
    for column in _columns():
        if column.name not in present:
            op.add_column(TABLE, column)


def downgrade() -> None:
    present = _present()
    if present is None:
        return
    op.execute(f"UPDATE {TABLE} SET status = 'ordered' WHERE status = 'cancelled'")
    for column in reversed(_columns()):
        if column.name in present:
            op.drop_column(TABLE, column.name)
