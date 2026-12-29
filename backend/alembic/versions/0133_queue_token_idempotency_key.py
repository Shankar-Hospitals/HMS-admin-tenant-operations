"""HMS-R012: one token per submission of the token form (tenant schemas only).

Adds ``queue_tokens.idempotency_key`` (nullable, unique): the screen sends one key per filled-in form, so a double click
or a retry after a lost answer returns the token already issued. Older tokens keep NULL. Downgrade drops it.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0133"
down_revision = "0132"
branch_labels = None
depends_on = None

TABLE = "queue_tokens"
COLUMN = "idempotency_key"
NAME = "uq_queue_tokens_idempotency_key"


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
        op.add_column(TABLE, sa.Column(COLUMN, sa.String(64), nullable=True))
        op.create_unique_constraint(NAME, TABLE, [COLUMN])


def downgrade() -> None:
    present, exists = _state()
    if present and exists:
        op.drop_constraint(NAME, TABLE, type_="unique")
        op.drop_column(TABLE, COLUMN)
