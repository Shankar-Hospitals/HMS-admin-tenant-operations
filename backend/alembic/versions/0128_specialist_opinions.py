"""A-64: specialist opinions (tenant schemas only).

``specialist_opinions``: the visit's doctor asks another doctor or department a question; the answer is signed and
goes back to the visit's doctor, who keeps the patient. ``specialist_opinion_files``: the ECG, X-ray or report files
attached to a request (the files themselves are in document storage). Downgrade drops both tables.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0128"
down_revision = "0127"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)
TS = sa.DateTime(timezone=True)


def _tenant_schema(table: str) -> tuple[bool, bool]:
    """(is a tenant schema, already has ``table``)"""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    tenant = schema != "public" and inspector.has_table("visits", schema=schema)
    return tenant, tenant and inspector.has_table(table, schema=schema)


def _timestamps() -> list[sa.Column]:
    return [sa.Column(name, TS, server_default=sa.func.now(), nullable=False) for name in ("created_at", "updated_at")]


def upgrade() -> None:
    tenant, exists = _tenant_schema("specialist_opinions")
    if not tenant or exists:
        return
    op.create_table(
        "specialist_opinions",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("visit_id", UUID, sa.ForeignKey("visits.id"), nullable=False),
        sa.Column("patient_id", UUID, sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("from_doctor_id", UUID, sa.ForeignKey("doctors.id"), nullable=False),
        sa.Column("to_doctor_id", UUID, sa.ForeignKey("doctors.id")),
        sa.Column("to_department_id", UUID, sa.ForeignKey("departments.id")),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("urgency", sa.String(10), nullable=False, server_default="routine"),
        sa.Column("status", sa.String(20), nullable=False, server_default="REQUESTED"),
        sa.Column("see_patient_at", TS),
        sa.Column("token_no", sa.Integer()),
        sa.Column("token_date", sa.Date()),
        sa.Column("called_in_at", TS),
        sa.Column("visit_declined_reason", sa.Text()),
        sa.Column("findings", sa.Text()),
        sa.Column("advice", sa.Text()),
        sa.Column("suggested_medicines", sa.Text()),
        sa.Column("advise_visit", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("signed_at", TS),
        sa.Column("signed_by", UUID),
        sa.Column("signed_name", sa.String(255)),
        sa.Column("signed_registration", sa.String(255)),
        sa.Column("read_at", TS),
        sa.Column("read_by", UUID),
        sa.Column("closed_at", TS),
        sa.Column("closed_by", UUID),
        sa.Column("close_reason", sa.Text()),
        sa.Column("fee", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("billing_status", sa.String(20), nullable=False, server_default="NONE"),
        sa.Column("billed_at", TS),
        sa.Column("billed_by", UUID),
        sa.Column("invoice_line_id", UUID, sa.ForeignKey("invoice_lines.id")),
        *_timestamps(),
        sa.CheckConstraint("status IN ('REQUESTED', 'SEE_PATIENT', 'ANSWERED', 'DECLINED', 'CANCELLED')",
                           name="ck_specialist_opinions_status"),
        sa.CheckConstraint("urgency IN ('routine', 'urgent')", name="ck_specialist_opinions_urgency"),
        sa.CheckConstraint("billing_status IN ('NONE', 'UNBILLED', 'BILLED')", name="ck_specialist_opinions_billing"),
        sa.CheckConstraint("to_doctor_id IS NOT NULL OR to_department_id IS NOT NULL",
                           name="ck_specialist_opinions_target"),
        sa.CheckConstraint("fee >= 0", name="ck_specialist_opinions_fee"),
        sa.CheckConstraint("status <> 'ANSWERED' OR (findings IS NOT NULL AND signed_at IS NOT NULL)",
                           name="ck_specialist_opinions_signed"),
    )
    for column in ("visit_id", "patient_id", "to_doctor_id", "to_department_id", "status", "billing_status"):
        op.create_index(f"ix_specialist_opinions_{column}", "specialist_opinions", [column])
    op.create_table(
        "specialist_opinion_files",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("opinion_id", UUID, sa.ForeignKey("specialist_opinions.id"), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("file_key", sa.String(255), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("uploaded_by", UUID, nullable=False),
        *_timestamps(),
    )
    op.create_index("ix_specialist_opinion_files_opinion_id", "specialist_opinion_files", ["opinion_id"])


def downgrade() -> None:
    _, exists = _tenant_schema("specialist_opinions")
    if exists:
        op.drop_table("specialist_opinion_files")
        op.drop_table("specialist_opinions")
