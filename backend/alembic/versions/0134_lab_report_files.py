"""HMS-R016: uploaded lab report files, kept inside the hospital (tenant schemas only).

Replacing a report keeps the earlier row. Downgrade drops the table; the files stay on disk.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0134"
down_revision = "0133"
branch_labels = None
depends_on = None

TABLE = "lab_report_files"
UUID = postgresql.UUID(as_uuid=True)


def _state() -> tuple[bool, bool]:
    """(this is a tenant schema with lab orders, the table exists)."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("lab_orders", schema=schema):
        return False, False
    return True, inspector.has_table(TABLE, schema=schema)


def upgrade() -> None:
    tenant, exists = _state()
    if not tenant or exists:
        return
    op.create_table(
        TABLE,
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("lab_order_id", UUID, sa.ForeignKey("lab_orders.id"), nullable=False),
        sa.Column("file_key", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("uploaded_by_user_id", UUID, nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("replaced_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_lab_report_files_lab_order_id", TABLE, ["lab_order_id"])
    op.create_index("uq_lab_report_files_current", TABLE, ["lab_order_id"], unique=True,
                    postgresql_where=sa.text("replaced_at IS NULL"))


def downgrade() -> None:
    tenant, exists = _state()
    if tenant and exists:
        op.drop_table(TABLE)
