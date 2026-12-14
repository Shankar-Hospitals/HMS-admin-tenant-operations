"""A-48: DPDP privacy notice and patient consent record (tenant schemas only).

``privacy_notices`` (one row per version) and ``patient_consents`` (one row per patient, notice version and
purpose). New tables only; downgrade drops both.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0119"
down_revision = "0118"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("patients", schema=schema):
        return
    if not inspector.has_table("privacy_notices", schema=schema):
        op.create_table(
            "privacy_notices",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("version", sa.Integer(), nullable=False, unique=True),
            sa.Column("text_en", sa.Text(), nullable=False),
            sa.Column("local_language", sa.String(10)),
            sa.Column("text_local", sa.Text()),
            sa.Column("published_by", postgresql.UUID(as_uuid=True)),
            sa.Column("published_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
    if not inspector.has_table("patient_consents", schema=schema):
        op.create_table(
            "patient_consents",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("patient_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("patients.id"), nullable=False),
            sa.Column("notice_version", sa.Integer(), nullable=False),
            sa.Column("purpose", sa.String(20), nullable=False),
            sa.Column("granted", sa.Boolean(), nullable=False),
            sa.Column("channel", sa.String(20), nullable=False),
            sa.Column("given_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("captured_by", postgresql.UUID(as_uuid=True)),
            sa.Column("withdrawn_at", sa.DateTime(timezone=True)),
            sa.Column("withdrawn_by", postgresql.UUID(as_uuid=True)),
            sa.Column("withdraw_reason", sa.Text()),
            sa.CheckConstraint("purpose IN ('treatment', 'messaging', 'research')", name="ck_patient_consents_purpose"),
            sa.CheckConstraint("channel IN ('reception', 'public', 'patient_app')", name="ck_patient_consents_channel"),
        )
        op.create_index("ix_patient_consents_patient_id", "patient_consents", ["patient_id"])
        op.create_index("ix_patient_consents_patient_purpose", "patient_consents", ["patient_id", "purpose", "given_at"])


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public":
        return
    for table in ("patient_consents", "privacy_notices"):
        if inspector.has_table(table, schema=schema):
            op.drop_table(table)
