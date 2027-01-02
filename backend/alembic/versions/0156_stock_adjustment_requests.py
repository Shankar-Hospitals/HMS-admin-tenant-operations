"""HMS-R056: a stock adjustment is asked for by one person and approved by another.

Tenant schemas get ``stock_adjustment_requests``; ``public`` gets the permission to ask (PHARMACY_STOCK_ADJUST, which
store managers and administrators have, now approves). Downgrade is refused once a request was made.
"""
from __future__ import annotations

import uuid

import sqlalchemy as sa
from alembic import op

revision = "0156"
down_revision = "0155"
branch_labels = None
depends_on = None

TABLE = "stock_adjustment_requests"
CODE = "PHARMACY_STOCK_ADJUST_REQUEST"
ROLES = ("pharmacist", "store_manager", "hospital_admin")


def _look():
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    return bind, schema, lambda *names: all(inspector.has_table(n, schema=schema) for n in names)


def upgrade() -> None:
    bind, schema, has = _look()
    if schema == "public":
        if has("permissions", "role_permissions"):
            bind.execute(sa.text("""
                INSERT INTO public.permissions (id, code, name, is_active) VALUES (:id, :code, 'Ask for a pharmacy stock adjustment', true)
                ON CONFLICT (code) DO UPDATE SET name = EXCLUDED.name, is_active = true
            """), {"id": str(uuid.uuid4()), "code": CODE})
            for role in ROLES:
                bind.execute(sa.text("""
                    INSERT INTO public.role_permissions (role, permission_id) SELECT :role, id FROM public.permissions WHERE code = :code
                    ON CONFLICT (role, permission_id) DO NOTHING
                """), {"role": role, "code": CODE})
        return
    if has(TABLE) or not has("inventory_batches", "pharmacy_locations", "stock_transactions"):
        return
    when = sa.DateTime(timezone=True)
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("facility_id", sa.Uuid(), nullable=False),
        sa.Column("pharmacy_location_id", sa.Uuid(), sa.ForeignKey("pharmacy_locations.id"), nullable=False),
        sa.Column("medicine_id", sa.Uuid(), nullable=False),
        sa.Column("inventory_batch_id", sa.Uuid(), sa.ForeignKey("inventory_batches.id"), nullable=False),
        sa.Column("reference_id", sa.Uuid(), nullable=False, unique=True),
        sa.Column("quantity", sa.Numeric(12, 3), nullable=False),
        sa.Column("balance_when_asked", sa.Numeric(12, 3), nullable=False),
        sa.Column("reason", sa.String(255), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("requested_at", when, nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", when, nullable=True),
        sa.Column("decision_note", sa.String(255), nullable=True),
        sa.Column("stock_transaction_id", sa.Uuid(), sa.ForeignKey("stock_transactions.id"), nullable=True),
        sa.CheckConstraint("quantity <> 0", name="ck_stock_adjustment_requests_quantity"),
        sa.CheckConstraint("status IN ('PENDING', 'APPROVED', 'REJECTED', 'WITHDRAWN')", name="ck_stock_adjustment_requests_status"),
        sa.CheckConstraint("status <> 'APPROVED' OR decided_by <> requested_by", name="ck_stock_adjustment_requests_two_people"),
    )
    op.create_index("uq_stock_adjustment_requests_waiting", TABLE, ["inventory_batch_id"], unique=True,
                    postgresql_where=sa.text("status = 'PENDING'"))
    for name in ("facility_id", "status"):
        op.create_index(f"ix_{TABLE}_{name}", TABLE, [name])


def downgrade() -> None:
    bind, schema, has = _look()
    if schema == "public":
        if has("permissions", "role_permissions"):
            bind.execute(sa.text("DELETE FROM public.role_permissions WHERE permission_id IN (SELECT id FROM public.permissions WHERE code = :c)"), {"c": CODE})
            bind.execute(sa.text("DELETE FROM public.permissions WHERE code = :c"), {"c": CODE})
        return
    if not has(TABLE):
        return
    if bind.execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first():
        raise RuntimeError("Stock adjustments were asked for; downgrade would lose who asked and who approved")
    op.drop_table(TABLE)
