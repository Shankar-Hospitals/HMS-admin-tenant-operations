"""A-52: patient merge (tenant schemas only).

``patients.merged_into_id`` / ``merged_at``: a merged (duplicate) record points to the patient kept, so its UHID
still finds that patient. ``patient_merges`` records each merge, the ids of every row it moved per table (so an
admin can undo it), and the undo. Downgrade drops both; it does not move rows back (undo merges first).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0125"
down_revision = "0124"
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
    uuid = postgresql.UUID(as_uuid=True)
    columns = {c["name"] for c in inspector.get_columns("patients", schema=schema)}
    if "merged_into_id" not in columns:
        op.add_column("patients", sa.Column("merged_into_id", uuid, sa.ForeignKey("patients.id")))
        op.add_column("patients", sa.Column("merged_at", sa.DateTime(timezone=True)))
        op.create_index("ix_patients_merged_into_id", "patients", ["merged_into_id"])
    if inspector.has_table("patient_merges", schema=schema):
        return
    op.create_table(
        "patient_merges",
        sa.Column("id", uuid, primary_key=True, nullable=False),
        sa.Column("source_patient_id", uuid, sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("target_patient_id", uuid, sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("source_uhid", sa.String(20), nullable=False),
        sa.Column("target_uhid", sa.String(20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("moved", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(20), nullable=False, server_default="MERGED"),
        sa.Column("merged_by", uuid, nullable=False),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("undone_by", uuid),
        sa.Column("undone_at", sa.DateTime(timezone=True)),
        sa.Column("undo_reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('MERGED', 'UNDONE')", name="ck_patient_merges_status"),
        sa.CheckConstraint("source_patient_id <> target_patient_id", name="ck_patient_merges_distinct"),
    )
    op.create_index("ix_patient_merges_source", "patient_merges", ["source_patient_id"])
    op.create_index("ix_patient_merges_target", "patient_merges", ["target_patient_id"])


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("patients", schema=schema):
        return
    if inspector.has_table("patient_merges", schema=schema):
        op.drop_table("patient_merges")
    columns = {c["name"] for c in inspector.get_columns("patients", schema=schema)}
    if "merged_into_id" in columns:
        op.drop_index("ix_patients_merged_into_id", table_name="patients")
        op.drop_column("patients", "merged_at")
        op.drop_column("patients", "merged_into_id")
