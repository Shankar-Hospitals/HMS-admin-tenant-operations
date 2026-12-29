"""HMS-R023: index for patient messages by day (tenant schemas only).

The admin dashboard counts the day's messages every minute; without the index each count reads every message ever sent.
Adds one index; downgrade drops it.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0137"
down_revision = "0136"
branch_labels = None
depends_on = None

TABLE = "notifications"
NAME = "ix_notifications_created_at"


def _state() -> tuple[bool, bool]:
    """(the table is in this schema, the index exists)."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table(TABLE, schema=schema):
        return False, False
    return True, NAME in {i["name"] for i in inspector.get_indexes(TABLE, schema=schema)}


def upgrade() -> None:
    present, exists = _state()
    if present and not exists:
        op.create_index(NAME, TABLE, ["created_at"])


def downgrade() -> None:
    present, exists = _state()
    if present and exists:
        op.drop_index(NAME, table_name=TABLE)
