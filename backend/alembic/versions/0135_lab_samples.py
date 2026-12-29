"""HMS-R018: every sample taken for a lab order, with why it was rejected (tenant schemas only).

Orders collected before this have no row until their sample is rejected. Downgrade drops the table; the audit log keeps
the reasons.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0135"
down_revision = "0134"
branch_labels = None
depends_on = None

TABLE = "lab_samples"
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
        sa.Column("number", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("replaces_sample_id", UUID, sa.ForeignKey("lab_samples.id")),
        sa.Column("collected_at", sa.DateTime(timezone=True)),
        sa.Column("collected_by_user_id", UUID),
        sa.Column("rejected_at", sa.DateTime(timezone=True)),
        sa.Column("rejected_by_user_id", UUID),
        sa.Column("rejection_reason", sa.String(500)),
        sa.UniqueConstraint("number", name="uq_lab_samples_number"),
        sa.UniqueConstraint("lab_order_id", "attempt", name="uq_lab_samples_attempt"),
        sa.CheckConstraint("rejected_at IS NULL OR rejection_reason IS NOT NULL", name="ck_lab_samples_reason"),
    )


def downgrade() -> None:
    tenant, exists = _state()
    if tenant and exists:
        op.drop_table(TABLE)
