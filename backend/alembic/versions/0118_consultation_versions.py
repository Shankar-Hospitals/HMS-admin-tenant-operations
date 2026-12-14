"""A-47: consultation version history, provisional diagnosis and advice (tenant schemas only).

* ``consultations.provisional_diagnosis_icd10`` (JSONB) and ``consultations.advice`` (text). The existing
  ``diagnosis_icd10`` column is the final diagnosis; its data stays where it is.
* ``consultation_versions``: one immutable snapshot per completion and per amendment. Every consultation that is
  already completed or amended gets version 1 from its current content, so history starts from today's text.

Downgrade drops the table and the two columns (provisional diagnoses, advice and history are lost).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0118"
down_revision = "0117"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("consultations", schema=schema):
        return
    columns = {c["name"] for c in inspector.get_columns("consultations", schema=schema)}
    if "provisional_diagnosis_icd10" not in columns:
        op.add_column("consultations", sa.Column("provisional_diagnosis_icd10", postgresql.JSONB()))
    if "advice" not in columns:
        op.add_column("consultations", sa.Column("advice", sa.Text()))
    if inspector.has_table("consultation_versions", schema=schema):
        return
    op.create_table(
        "consultation_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("consultation_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("consultations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True)),
        sa.Column("created_by_role", sa.String(50)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("consultation_id", "version", name="uq_consultation_versions_version"),
    )
    op.create_index("ix_consultation_versions_consultation_id", "consultation_versions", ["consultation_id"])
    # Version 1 for consultations already signed off. Author unknown (NULL); the timestamp is the completion time.
    op.execute(sa.text("""
        INSERT INTO consultation_versions (id, consultation_id, version, snapshot, reason, created_at)
        SELECT gen_random_uuid(), c.id, 1,
               jsonb_build_object(
                   'status', c.status,
                   'chief_complaint', c.chief_complaint,
                   'history', c.history,
                   'examination', c.examination,
                   'provisional_diagnosis_icd10', c.provisional_diagnosis_icd10,
                   'diagnosis_icd10', c.diagnosis_icd10,
                   'advice', c.advice,
                   'notes', c.notes,
                   'follow_up_date', to_char(c.follow_up_date, 'YYYY-MM-DD')),
               'Recorded when version history was introduced',
               COALESCE(c.amended_at, c.completed_at, c.updated_at, now())
        FROM consultations c
        WHERE c.status IN ('completed', 'amended')
    """))


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("consultations", schema=schema):
        return
    if inspector.has_table("consultation_versions", schema=schema):
        op.drop_table("consultation_versions")
    columns = {c["name"] for c in inspector.get_columns("consultations", schema=schema)}
    if "advice" in columns:
        op.drop_column("consultations", "advice")
    if "provisional_diagnosis_icd10" in columns:
        op.drop_column("consultations", "provisional_diagnosis_icd10")
