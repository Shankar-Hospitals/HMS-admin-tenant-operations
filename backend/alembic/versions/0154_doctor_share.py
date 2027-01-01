"""HMS-R053 (A-32): share of consultants and its monthly statements (tenant schemas only).

Adds four tables, ``services.package_doctor_amount`` (what a doctor gets for a consultation inside a package) and
``patient_packages.doctor_amount`` (the same, as it was when the package was sold). Downgrade is refused once a month was closed.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0154"
down_revision = "0153"
branch_labels = None
depends_on = None

NEEDED = ("doctors", "visits", "services", "patient_packages")


def _look():
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    tenant = schema != "public" and all(inspector.has_table(t, schema=schema) for t in NEEDED)
    return tenant, lambda t: inspector.has_table(t, schema=schema), \
        lambda t, c: c in {x["name"] for x in inspector.get_columns(t, schema=schema)}


def upgrade() -> None:
    tenant, table, column = _look()
    if not tenant:
        return
    when, money = sa.DateTime(timezone=True), sa.Numeric(12, 2)
    if not column("services", "package_doctor_amount"):
        op.add_column("services", sa.Column("package_doctor_amount", money, nullable=True))
    if not column("patient_packages", "doctor_amount"):
        op.add_column("patient_packages", sa.Column("doctor_amount", money, nullable=False, server_default=sa.text("0")))
    stamps = lambda: [sa.Column(n, when, nullable=False, server_default=sa.func.now()) for n in ("created_at", "updated_at")]     # noqa: E731
    if not table("doctor_share_terms"):
        op.create_table(
            "doctor_share_terms",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("doctor_id", sa.Uuid(), sa.ForeignKey("doctors.id"), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("is_consultant", sa.Boolean(), nullable=False),
            sa.Column("monthly_amount", money, nullable=False),
            sa.Column("guaranteed", sa.Boolean(), nullable=False),
            sa.Column("hospital_kind", sa.String(10), nullable=False),
            sa.Column("hospital_part", money, nullable=False),
            sa.Column("created_by", sa.Uuid(), nullable=False),
            *stamps(),
            sa.UniqueConstraint("doctor_id", "effective_from", name="uq_doctor_share_terms_month"),
            sa.CheckConstraint("monthly_amount >= 0 AND hospital_part >= 0", name="ck_doctor_share_terms_amounts"),
            sa.CheckConstraint("hospital_kind IN ('amount', 'percent') AND (hospital_kind = 'amount' OR hospital_part <= 100)", name="ck_doctor_share_terms_kind"),
        )
    if not table("procedure_shares"):
        op.create_table(
            "procedure_shares",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("service_id", sa.Uuid(), sa.ForeignKey("services.id"), nullable=False),
            sa.Column("effective_from", sa.Date(), nullable=False),
            sa.Column("doctor_kind", sa.String(10), nullable=False),
            sa.Column("doctor_part", money, nullable=False),
            sa.Column("created_by", sa.Uuid(), nullable=False),
            *stamps(),
            sa.UniqueConstraint("service_id", "effective_from", name="uq_procedure_shares_month"),
            sa.CheckConstraint("doctor_part >= 0 AND doctor_kind IN ('amount', 'percent') AND (doctor_kind = 'amount' OR doctor_part <= 100)",
                               name="ck_procedure_shares_part"),
        )
    if not table("doctor_share_months"):
        op.create_table(
            "doctor_share_months",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("month", sa.Date(), nullable=False, unique=True),
            sa.Column("total", money, nullable=False),
            sa.Column("closed_at", when, nullable=False),
            sa.Column("closed_by", sa.Uuid(), nullable=False),
        )
    if not table("doctor_share_entries"):
        op.create_table(
            "doctor_share_entries",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("month_id", sa.Uuid(), sa.ForeignKey("doctor_share_months.id"), nullable=False),
            sa.Column("doctor_id", sa.Uuid(), sa.ForeignKey("doctors.id"), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("sign", sa.SmallInteger(), nullable=False),
            sa.Column("ref", sa.Uuid(), nullable=True),
            sa.Column("visit_id", sa.Uuid(), sa.ForeignKey("visits.id"), nullable=True),
            sa.Column("day", sa.Date(), nullable=False),
            sa.Column("description", sa.String(300), nullable=False),
            sa.Column("fee", money, nullable=False),
            sa.Column("share", money, nullable=False),
        )
        for name in ("month_id", "doctor_id", "ref"):
            op.create_index(f"ix_doctor_share_entries_{name}", "doctor_share_entries", [name])


def downgrade() -> None:
    tenant, table, _ = _look()
    if not tenant or not table("doctor_share_months"):
        return
    if op.get_bind().execute(sa.text("SELECT 1 FROM doctor_share_months LIMIT 1")).first():
        raise RuntimeError("Months were closed; downgrade would lose their statements")
    for name in ("doctor_share_entries", "doctor_share_months", "doctor_share_terms", "procedure_shares"):
        op.drop_table(name)
    op.drop_column("patient_packages", "doctor_amount")
    op.drop_column("services", "package_doctor_amount")
