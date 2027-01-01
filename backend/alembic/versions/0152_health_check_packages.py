"""HMS-R053 (A-31): the parts of a check-up package, and the packages patients bought (tenant schemas only).

Adds three tables, ``services.package_valid_days`` and ``lab_orders.patient_package_id``. Downgrade is refused while a
package was sold: what the patient is still owed must not be lost.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0152"
down_revision = "0151"
branch_labels = None
depends_on = None

NEEDED = ("services", "departments", "patients", "visits", "invoice_lines", "lab_orders", "procedure_orders")


def _look():
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    tenant = schema != "public" and all(inspector.has_table(t, schema=schema) for t in NEEDED)
    return tenant, lambda t: inspector.has_table(t, schema=schema), \
        lambda t, c: c in {x["name"] for x in inspector.get_columns(t, schema=schema)}


def _times():
    when = sa.DateTime(timezone=True)
    return [sa.Column(name, when, nullable=False, server_default=sa.func.now()) for name in ("created_at", "updated_at")]


def _ref(name: str, table: str, **kw) -> sa.Column:
    return sa.Column(name, sa.Uuid(), sa.ForeignKey(f"{table}.id"), **kw)


def upgrade() -> None:
    tenant, table, column = _look()
    if not tenant:
        return
    if not column("services", "package_valid_days"):
        op.add_column("services", sa.Column("package_valid_days", sa.Integer(), nullable=True))
    if not table("package_parts"):
        op.create_table(
            "package_parts",
            sa.Column("id", sa.Uuid(), primary_key=True),
            _ref("package_id", "services", nullable=False),
            sa.Column("position", sa.Integer(), nullable=False),
            _ref("service_id", "services", nullable=True),
            _ref("department_id", "departments", nullable=True),
            sa.Column("qty", sa.Integer(), nullable=False, server_default="1"),
            *_times(),
            sa.CheckConstraint("(service_id IS NULL) <> (department_id IS NULL)", name="ck_package_parts_what"),
            sa.CheckConstraint("qty BETWEEN 1 AND 20", name="ck_package_parts_qty"),
        )
        op.create_index("ix_package_parts_package_id", "package_parts", ["package_id"])
    if not table("patient_packages"):
        op.create_table(
            "patient_packages",
            sa.Column("id", sa.Uuid(), primary_key=True),
            _ref("patient_id", "patients", nullable=False),
            _ref("visit_id", "visits", nullable=False),
            _ref("service_id", "services", nullable=False),
            _ref("invoice_line_id", "invoice_lines", nullable=False, unique=True),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("valid_until", sa.Date(), nullable=False),
            sa.Column("sold_by", sa.Uuid(), nullable=False),
            *_times(),
        )
        op.create_index("ix_patient_packages_patient_id", "patient_packages", ["patient_id"])
        op.create_index("ix_patient_packages_visit_id", "patient_packages", ["visit_id"])
    if not table("patient_package_parts"):
        op.create_table(
            "patient_package_parts",
            sa.Column("id", sa.Uuid(), primary_key=True),
            _ref("patient_package_id", "patient_packages", nullable=False),
            sa.Column("position", sa.Integer(), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("name", sa.String(200), nullable=False),
            _ref("service_id", "services", nullable=True),
            _ref("department_id", "departments", nullable=True),
            _ref("lab_order_id", "lab_orders", nullable=True),
            _ref("procedure_order_id", "procedure_orders", nullable=True),
            _ref("visit_id", "visits", nullable=True),
            *_times(),
        )
        op.create_index("ix_patient_package_parts_patient_package_id", "patient_package_parts", ["patient_package_id"])
        op.create_index("ix_patient_package_parts_visit_id", "patient_package_parts", ["visit_id"])
    if not column("lab_orders", "patient_package_id"):
        op.add_column("lab_orders", sa.Column("patient_package_id", sa.Uuid(), nullable=True))
        op.create_foreign_key("fk_lab_orders_patient_package", "lab_orders", "patient_packages", ["patient_package_id"], ["id"])


def downgrade() -> None:
    tenant, table, column = _look()
    if not tenant or not table("patient_packages"):
        return
    if op.get_bind().execute(sa.text("SELECT 1 FROM patient_packages LIMIT 1")).first():
        raise RuntimeError("Packages were sold; downgrade would lose what patients are still owed")
    op.drop_constraint("fk_lab_orders_patient_package", "lab_orders", type_="foreignkey")
    op.drop_column("lab_orders", "patient_package_id")
    for name in ("patient_package_parts", "patient_packages", "package_parts"):
        op.drop_table(name)
    op.drop_column("services", "package_valid_days")
