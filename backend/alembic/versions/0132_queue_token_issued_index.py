"""HMS-R005: index for today's queue (tenant schemas only).

The queue page reads the tokens of the day every few seconds; without the index each read goes through every token ever
issued. Adds one index; downgrade drops it.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0132"
down_revision = "0131"
branch_labels = None
depends_on = None

TABLE = "queue_tokens"
NAME = "ix_queue_tokens_issued_at"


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
        op.create_index(NAME, TABLE, ["issued_at"])


def downgrade() -> None:
    present, exists = _state()
    if present and exists:
        op.drop_index(NAME, table_name=TABLE)
