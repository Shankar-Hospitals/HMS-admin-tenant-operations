"""A-27: medical certificates and procedure consent forms (tenant schemas only).

``certificate_templates`` (hospital wording per kind), ``medical_certificates`` numbered ``MC-000001`` from
``medical_certificate_number_seq`` and ``consent_forms`` numbered ``CF-000001`` from ``consent_form_number_seq``,
per hospital. New tables and sequences only; downgrade drops them.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0120"
down_revision = "0119"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def _uuid(name: str, nullable: bool = True, **kw) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable, **kw)


def _timestamps() -> list[sa.Column]:
    return [sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)]


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("patients", schema=schema):
        return
    if inspector.has_table("certificate_templates", schema=schema):
        return
    op.execute("CREATE SEQUENCE IF NOT EXISTS medical_certificate_number_seq")
    op.execute("CREATE SEQUENCE IF NOT EXISTS consent_form_number_seq")
    op.create_table(
        "certificate_templates",
        _uuid("id", primary_key=True, nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _uuid("created_by"),
        *_timestamps(),
        sa.CheckConstraint("kind IN ('sick_leave', 'fitness', 'general', 'consent')",
                           name="ck_certificate_templates_kind"),
    )
    op.create_index("ix_certificate_templates_kind", "certificate_templates", ["kind"])
    op.create_table(
        "medical_certificates",
        _uuid("id", primary_key=True, nullable=False),
        sa.Column("certificate_number", sa.String(20), nullable=False, unique=True),
        _uuid("visit_id", nullable=False),
        _uuid("patient_id", nullable=False),
        _uuid("doctor_id", nullable=False),
        _uuid("template_id"),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("from_date", sa.Date()),
        sa.Column("to_date", sa.Date()),
        sa.Column("days", sa.Integer()),
        sa.Column("diagnosis", sa.Text()),
        sa.Column("addressed_to", sa.String(255)),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("remarks", sa.Text()),
        sa.Column("status", sa.String(12), nullable=False, server_default="ISSUED"),
        sa.Column("issued_on", sa.Date(), nullable=False),
        _uuid("issued_by"),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        _uuid("cancelled_by"),
        sa.Column("cancel_reason", sa.Text()),
        *_timestamps(),
        sa.ForeignKeyConstraint(["visit_id"], ["visits.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.ForeignKeyConstraint(["doctor_id"], ["doctors.id"]),
        sa.ForeignKeyConstraint(["template_id"], ["certificate_templates.id"]),
        sa.CheckConstraint("kind IN ('sick_leave', 'fitness', 'general')", name="ck_medical_certificates_kind"),
        sa.CheckConstraint("status IN ('ISSUED', 'CANCELLED')", name="ck_medical_certificates_status"),
        sa.CheckConstraint("to_date IS NULL OR from_date IS NULL OR to_date >= from_date",
                           name="ck_medical_certificates_dates"),
    )
    op.create_index("ix_medical_certificates_visit_id", "medical_certificates", ["visit_id"])
    op.create_index("ix_medical_certificates_patient_id", "medical_certificates", ["patient_id"])
    op.create_table(
        "consent_forms",
        _uuid("id", primary_key=True, nullable=False),
        sa.Column("consent_number", sa.String(20), nullable=False, unique=True),
        _uuid("visit_id", nullable=False),
        _uuid("patient_id", nullable=False),
        _uuid("doctor_id", nullable=False),
        _uuid("template_id"),
        sa.Column("procedure_name", sa.String(255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING_SIGNATURE"),
        _uuid("created_by"),
        sa.Column("signer_name", sa.String(255)),
        sa.Column("signer_relation", sa.String(50)),
        sa.Column("witness_name", sa.String(255)),
        sa.Column("signed_via", sa.String(10)),
        sa.Column("signed_file_key", sa.String(400)),
        sa.Column("signed_file_type", sa.String(50)),
        sa.Column("signed_file_sha256", sa.String(64)),
        sa.Column("signed_at", sa.DateTime(timezone=True)),
        _uuid("signature_recorded_by"),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        _uuid("cancelled_by"),
        sa.Column("cancel_reason", sa.Text()),
        *_timestamps(),
        sa.ForeignKeyConstraint(["visit_id"], ["visits.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.ForeignKeyConstraint(["doctor_id"], ["doctors.id"]),
        sa.ForeignKeyConstraint(["template_id"], ["certificate_templates.id"]),
        sa.CheckConstraint("status IN ('PENDING_SIGNATURE', 'SIGNED', 'CANCELLED')", name="ck_consent_forms_status"),
        sa.CheckConstraint("signed_via IS NULL OR signed_via IN ('signature', 'scan')",
                           name="ck_consent_forms_signed_via"),
    )
    op.create_index("ix_consent_forms_visit_id", "consent_forms", ["visit_id"])
    op.create_index("ix_consent_forms_patient_id", "consent_forms", ["patient_id"])


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    if schema == "public" or not sa.inspect(bind).has_table("certificate_templates", schema=schema):
        return
    op.drop_table("consent_forms")
    op.drop_table("medical_certificates")
    op.drop_table("certificate_templates")
    op.execute("DROP SEQUENCE IF EXISTS consent_form_number_seq")
    op.execute("DROP SEQUENCE IF EXISTS medical_certificate_number_seq")
