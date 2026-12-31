"""HMS-R044: a payment account of its own for the pharmacy and the lab (BD-16).

``public``: the provider lists of the connection tables accept ``razorpay_pharmacy`` and ``razorpay_lab``.
Tenant schemas: which account an online order, a payment and a refund belong to (NULL: the hospital's, as before),
which payment a refund returns and how that went, and one open lab bill per visit.

Downgrade of a tenant schema drops these columns. Downgrade of ``public`` is refused while such a connection exists.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0145"
down_revision = "0144"
branch_labels = None
depends_on = None

BEFORE = ("twilio", "msg91", "razorpay", "cloudinary")
ADDED = ("razorpay_pharmacy", "razorpay_lab")
CHECKS = {
    "tenant_provider_connections": "ck_provider_connections_provider",
    "tenant_provider_credential_versions": "ck_provider_credentials_provider",
    "tenant_provider_webhook_routes": "ck_provider_webhook_routes_provider",
    "tenant_provider_audit_events": "ck_provider_audit_events_provider",
}
COLUMNS = (
    ("invoices", "payment_account", sa.String(20)),
    ("payments", "account", sa.String(20)),
    ("refunds", "account", sa.String(20)),
    ("refunds", "payment_id", sa.Uuid()),
    ("refunds", "gateway_refund_id", sa.String(120)),
    ("refunds", "failure", sa.String(300)),
)
LAB_BILL = "uq_invoices_open_lab_bill"
REFUND_PAYMENT = "fk_refunds_payment"


def _schema() -> str:
    return op.get_bind().execute(sa.text("SELECT current_schema()")).scalar()


def _set_providers(providers: tuple[str, ...]) -> None:
    inspector = sa.inspect(op.get_bind())
    for table, name in CHECKS.items():
        if not inspector.has_table(table, schema="public"):
            continue
        if name in {c["name"] for c in inspector.get_check_constraints(table, schema="public")}:
            op.drop_constraint(name, table, type_="check", schema="public")
        op.create_check_constraint(name, table, "provider IN ({})".format(", ".join(f"'{p}'" for p in providers)),
                                   schema="public")


def _columns(schema: str, table: str) -> set[str] | None:
    inspector = sa.inspect(op.get_bind())
    return {c["name"] for c in inspector.get_columns(table, schema=schema)} if inspector.has_table(table, schema=schema) else None


def _indexes(schema: str) -> set[str]:
    return {i["name"] for i in sa.inspect(op.get_bind()).get_indexes("invoices", schema=schema)}


def upgrade() -> None:
    schema = _schema()
    if schema == "public":
        _set_providers(BEFORE + ADDED)
        return
    for table, name, type_ in COLUMNS:
        existing = _columns(schema, table)
        if existing is not None and name not in existing:
            op.add_column(table, sa.Column(name, type_, nullable=True))
            if name == "payment_id":
                op.create_foreign_key(REFUND_PAYMENT, "refunds", "payments", ["payment_id"], ["id"])
    if _columns(schema, "invoices") is not None and LAB_BILL not in _indexes(schema):
        op.create_index(LAB_BILL, "invoices", ["visit_id"], unique=True,
                        postgresql_where=sa.text("source = 'visit_lab' AND status NOT IN ('cancelled', 'refunded')"))


def downgrade() -> None:
    schema = _schema()
    if schema == "public":
        used = op.get_bind().execute(sa.text(
            "SELECT count(*) FROM public.tenant_provider_connections WHERE provider IN ('razorpay_pharmacy', 'razorpay_lab')"
        )).scalar()
        if used:
            raise RuntimeError("Remove the pharmacy and lab payment connections before going back to 0144")
        op.execute("DELETE FROM public.tenant_provider_audit_events WHERE provider IN ('razorpay_pharmacy', 'razorpay_lab')")
        _set_providers(BEFORE)
        return
    if _columns(schema, "invoices") is not None and LAB_BILL in _indexes(schema):
        op.drop_index(LAB_BILL, table_name="invoices")
    for table, name, _ in reversed(COLUMNS):
        existing = _columns(schema, table)
        if existing is not None and name in existing:
            if name == "payment_id":
                op.drop_constraint(REFUND_PAYMENT, "refunds", type_="foreignkey")
            op.drop_column(table, name)
