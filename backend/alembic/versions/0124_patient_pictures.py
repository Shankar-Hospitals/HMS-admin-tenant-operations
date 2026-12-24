"""A-59: approved pictures for the patient screen (tenant schemas only).

``patient_pictures``: a picture the hospital uploaded with its source and licence, linked to ICD-10 codes. Doctors
can show it to patients only after a doctor approved it: PENDING → APPROVED → RETIRED. The file itself is in document
storage. Downgrade drops the table.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0124"
down_revision = "0123"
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
    if inspector.has_table("patient_pictures", schema=schema):
        return
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "patient_pictures",
        sa.Column("id", uuid, primary_key=True, nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("icd10_codes", postgresql.JSONB(), nullable=False),
        sa.Column("source", sa.String(300), nullable=False),
        sa.Column("licence", sa.String(200), nullable=False),
        sa.Column("credit", sa.String(300)),
        sa.Column("storage_key", sa.String(200), nullable=False),
        sa.Column("content_type", sa.String(50), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("uploaded_by", uuid, nullable=False),
        sa.Column("approved_by", uuid),
        sa.Column("approved_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('PENDING', 'APPROVED', 'RETIRED')", name="ck_patient_pictures_status"),
    )
    op.create_index("ix_patient_pictures_status", "patient_pictures", ["status"])


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema != "public" and inspector.has_table("patient_pictures", schema=schema):
        op.drop_table("patient_pictures")
