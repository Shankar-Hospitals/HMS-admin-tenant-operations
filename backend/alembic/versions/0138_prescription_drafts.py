"""HMS-R024: unsaved medicines of the prescription page (tenant schemas only).

One row per visit, removed when the prescription is saved. Downgrade drops the table and with it any unsaved text.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0138"
down_revision = "0137"
branch_labels = None
depends_on = None

TABLE = "prescription_drafts"
UUID = postgresql.UUID(as_uuid=True)


def _state() -> tuple[bool, bool]:
    """(this is a tenant schema with visits, the table exists)."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("visits", schema=schema):
        return False, False
    return True, inspector.has_table(TABLE, schema=schema)


def upgrade() -> None:
    tenant, exists = _state()
    if not tenant or exists:
        return
    op.create_table(
        TABLE,
        sa.Column("visit_id", UUID, sa.ForeignKey("visits.id", ondelete="CASCADE"), primary_key=True, nullable=False),
        sa.Column("form", postgresql.JSONB(), nullable=False),
        sa.Column("saved_by_user_id", UUID),
        sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    tenant, exists = _state()
    if tenant and exists:
        op.drop_table(TABLE)
