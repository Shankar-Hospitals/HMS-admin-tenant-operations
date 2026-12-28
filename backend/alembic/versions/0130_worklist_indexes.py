"""HMS-R004: indexes for the visit, lab, pharmacy and billing lists (tenant schemas only).

The lists now read today's rows plus older open ones, so they look rows up by date and by status. Adds indexes only;
downgrade drops them.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0130"
down_revision = "0129"
branch_labels = None
depends_on = None

INDEXES = {
    "visits": ("created_at", "status"),
    "lab_orders": ("ordered_at", "status"),
    "pharmacy_queue": ("updated_at", "status"),
    "invoices": ("created_at", "status"),
}


def _tenant_indexes():
    """(table, column, index name, exists already) for each index, empty outside a tenant schema."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public":
        return
    for table, columns in INDEXES.items():
        if not inspector.has_table(table, schema=schema):
            continue
        existing = {i["name"] for i in inspector.get_indexes(table, schema=schema)}
        for column in columns:
            name = f"ix_{table}_{column}"
            yield table, column, name, name in existing


def upgrade() -> None:
    for table, column, name, exists in list(_tenant_indexes()):
        if not exists:
            op.create_index(name, table, [column])


def downgrade() -> None:
    for table, _, name, exists in list(_tenant_indexes()):
        if exists:
            op.drop_index(name, table_name=table)
