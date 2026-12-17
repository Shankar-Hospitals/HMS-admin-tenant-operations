"""A-50: refunds paid out at a counter belong to a cash shift (tenant schemas only).

``refunds.payment_method`` (how the money went back), ``refunds.shift_id`` (the refunder's open cashier shift
for money handed back at a counter; NULL for gateway refunds and older rows) and ``refunds.refunded_by``.
Older rows are backfilled with the invoice's payment method; their shift stays NULL so closed shifts do not
change. Downgrade drops the three columns.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0121"
down_revision = "0120"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("refunds", schema=schema):
        return
    columns = {c["name"] for c in inspector.get_columns("refunds", schema=schema)}
    if "payment_method" not in columns:
        op.add_column("refunds", sa.Column("payment_method", sa.String(20)))
        op.execute("UPDATE refunds r SET payment_method = i.payment_method FROM invoices i"
                   " WHERE i.id = r.invoice_id AND r.payment_method IS NULL")
    if "shift_id" not in columns:
        op.add_column("refunds", sa.Column("shift_id", postgresql.UUID(as_uuid=True),
                                           sa.ForeignKey("cashier_shifts.id", name="fk_refunds_shift_id")))
        op.create_index("ix_refunds_shift_id", "refunds", ["shift_id"])
    if "refunded_by" not in columns:
        op.add_column("refunds", sa.Column("refunded_by", postgresql.UUID(as_uuid=True)))


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("refunds", schema=schema):
        return
    columns = {c["name"] for c in inspector.get_columns("refunds", schema=schema)}
    if "shift_id" in columns:
        op.drop_index("ix_refunds_shift_id", table_name="refunds")
        op.drop_column("refunds", "shift_id")
    for name in ("refunded_by", "payment_method"):
        if name in columns:
            op.drop_column("refunds", name)
