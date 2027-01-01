"""HMS-R046: indexes for searching the audit log by date and by person (tenant schemas only).

Adds indexes only; downgrade drops them.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0147"
down_revision = "0146"
branch_labels = None
depends_on = None

TABLE = "audit_logs"
INDEXES = {"ix_audit_logs_timestamp": ["timestamp"], "ix_audit_logs_user_id_timestamp": ["user_id", "timestamp"]}


def _existing() -> set[str] | None:
    """The table's indexes, or None when this run is not for a hospital's schema."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table(TABLE, schema=schema):
        return None
    return {i["name"] for i in inspector.get_indexes(TABLE, schema=schema)}


def upgrade() -> None:
    existing = _existing()
    if existing is None:
        return
    for name, columns in INDEXES.items():
        if name not in existing:
            op.create_index(name, TABLE, columns)


def downgrade() -> None:
    for name in (_existing() or set()) & set(INDEXES):
        op.drop_index(name, table_name=TABLE)
