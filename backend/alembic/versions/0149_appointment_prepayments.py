"""HMS-R047: money paid online for an appointment, before there is a bill (tenant schemas only).

Adds one table. Downgrade is refused while it holds money that was paid: that record must not be lost.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0149"
down_revision = "0148"
branch_labels = None
depends_on = None

TABLE = "appointment_prepayments"


def _here() -> tuple[bool, bool]:
    """Whether this run is for a hospital's schema, and whether the table is there."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    return schema != "public" and inspector.has_table("appointments", schema=schema), inspector.has_table(TABLE, schema=schema)


def upgrade() -> None:
    tenant, there = _here()
    if not tenant or there:
        return
    when = sa.DateTime(timezone=True)
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("appointment_id", sa.Uuid(), sa.ForeignKey("appointments.id"), nullable=False, unique=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("amount", sa.Numeric(12, 2), nullable=False),
        sa.Column("used_amount", sa.Numeric(12, 2), nullable=False, server_default=sa.text("0")),
        sa.Column("invoice_id", sa.Uuid(), sa.ForeignKey("invoices.id"), nullable=True),
        sa.Column("account", sa.String(20), nullable=False),
        sa.Column("order_id", sa.String(120), nullable=False, unique=True),
        sa.Column("payment_id", sa.String(120), nullable=True, unique=True),
        sa.Column("payment_method", sa.String(20), nullable=True),
        sa.Column("paid_at", when, nullable=True),
        sa.Column("return_reason", sa.String(300), nullable=True),
        sa.Column("failure", sa.String(300), nullable=True),
        sa.Column("gateway_refund_id", sa.String(120), nullable=True),
        sa.Column("returned_at", when, nullable=True),
        sa.Column("returned_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", when, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", when, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("amount > 0 AND used_amount >= 0 AND used_amount <= amount", name="ck_prepayments_amounts"),
        sa.CheckConstraint("status IN ('created', 'paid', 'used', 'to_return', 'returning', 'returned')", name="ck_prepayments_status"),
    )
    op.create_index("ix_prepayments_open", TABLE, ["status"], postgresql_where=sa.text("status NOT IN ('used', 'returned')"))
    op.create_index("ix_prepayments_paid_at", TABLE, ["paid_at"])


def downgrade() -> None:
    tenant, there = _here()
    if not tenant or not there:
        return
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} WHERE paid_at IS NOT NULL LIMIT 1")).first():
        raise RuntimeError("appointment_prepayments holds payments; downgrade would lose them")
    op.drop_table(TABLE)
