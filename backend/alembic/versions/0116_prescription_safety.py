"""A-26: drug–allergy and drug–drug interaction warnings (tenant schemas only).

``drug_interactions``: hospital-maintained pairs (generic name or therapeutic class, normalised) with a severity.
``prescription_items.safety_warnings`` (JSONB) and ``safety_override_reason``: what was flagged at prescribing and
the doctor's reason for prescribing anyway. Downgrade drops the table and both columns.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0116"
down_revision = "0115"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("prescription_items", schema=schema):
        return
    if not inspector.has_table("drug_interactions", schema=schema):
        op.create_table(
            "drug_interactions",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("subject_a", sa.String(200), nullable=False),
            sa.Column("subject_b", sa.String(200), nullable=False),
            sa.Column("severity", sa.String(20), nullable=False),
            sa.Column("note", sa.Text()),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", postgresql.UUID(as_uuid=True)),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("severity IN ('minor', 'moderate', 'major', 'contraindicated')",
                               name="ck_drug_interactions_severity"),
            sa.CheckConstraint("subject_a < subject_b", name="ck_drug_interactions_ordered"),
        )
        op.create_index("uq_drug_interactions_active_pair", "drug_interactions", ["subject_a", "subject_b"],
                        unique=True, postgresql_where=sa.text("is_active"))
    columns = {c["name"] for c in inspector.get_columns("prescription_items", schema=schema)}
    if "safety_warnings" not in columns:
        op.add_column("prescription_items", sa.Column("safety_warnings", postgresql.JSONB()))
    if "safety_override_reason" not in columns:
        op.add_column("prescription_items", sa.Column("safety_override_reason", sa.Text()))


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public":
        return
    if inspector.has_table("prescription_items", schema=schema):
        columns = {c["name"] for c in inspector.get_columns("prescription_items", schema=schema)}
        for name in ("safety_override_reason", "safety_warnings"):
            if name in columns:
                op.drop_column("prescription_items", name)
    if inspector.has_table("drug_interactions", schema=schema):
        op.drop_table("drug_interactions")
