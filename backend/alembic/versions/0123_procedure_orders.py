"""A-29: minor procedure orders on a visit, billed through the tariff (tenant schemas only).

``procedure_orders``: a doctor orders a tariff service of category ``procedure`` for a visit; the price is
snapshotted from the visit's rate plan at ordering. Ordering adds no charge: reception bills it if the patient
wants it (one line on the visit bill, source ``procedure``, ``source_ref`` = order id). Clinical status
ORDERED → DONE | CANCELLED; billing status UNBILLED → BILLED | DECLINED. A procedure is done after the bill is
paid, or before it when staff mark it urgent (``urgent``, ``urgent_reason``) and bill it later. Downgrade drops the
table.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0123"
down_revision = "0122"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("visits", schema=schema):
        return
    if inspector.has_table("procedure_orders", schema=schema):
        return
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "procedure_orders",
        sa.Column("id", uuid, primary_key=True, nullable=False),
        sa.Column("visit_id", uuid, sa.ForeignKey("visits.id"), nullable=False),
        sa.Column("patient_id", uuid, sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("service_id", uuid, sa.ForeignKey("services.id"), nullable=False),
        sa.Column("service_name", sa.String(200), nullable=False),
        sa.Column("qty", sa.Numeric(12, 3), nullable=False, server_default="1"),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("rate_plan_id", uuid, sa.ForeignKey("rate_plans.id")),
        sa.Column("status", sa.String(20), nullable=False, server_default="ORDERED"),
        sa.Column("notes", sa.Text()),
        sa.Column("ordered_by", uuid, nullable=False),
        sa.Column("ordered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("performed_by", uuid),
        sa.Column("performed_at", sa.DateTime(timezone=True)),
        sa.Column("performed_notes", sa.Text()),
        sa.Column("urgent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("urgent_reason", sa.Text()),
        sa.Column("cancelled_by", uuid),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        sa.Column("cancel_reason", sa.Text()),
        sa.Column("billing_status", sa.String(20), nullable=False, server_default="UNBILLED"),
        sa.Column("billed_by", uuid),
        sa.Column("billed_at", sa.DateTime(timezone=True)),
        sa.Column("invoice_line_id", uuid, sa.ForeignKey("invoice_lines.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('ORDERED', 'DONE', 'CANCELLED')", name="ck_procedure_orders_status"),
        sa.CheckConstraint("billing_status IN ('UNBILLED', 'BILLED', 'DECLINED')",
                           name="ck_procedure_orders_billing_status"),
        sa.CheckConstraint("qty > 0", name="ck_procedure_orders_qty"),
        sa.CheckConstraint("unit_price >= 0", name="ck_procedure_orders_price"),
    )
    op.create_index("ix_procedure_orders_visit_id", "procedure_orders", ["visit_id"])
    op.create_index("ix_procedure_orders_status", "procedure_orders", ["status"])
    op.create_index("ix_procedure_orders_billing_status", "procedure_orders", ["billing_status"])


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema != "public" and inspector.has_table("procedure_orders", schema=schema):
        op.drop_table("procedure_orders")
