"""A-53: follow-up recall list (tenant schemas only).

``follow_up_recalls``: what reception did about one consultation's follow-up date once it passed without a
visit: NO_ANSWER / CALLED (still open), BOOKED or DECLINED (closed). One row per consultation; the list itself
is computed from consultations and visits. Downgrade drops the table.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0126"
down_revision = "0125"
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
    if inspector.has_table("follow_up_recalls", schema=schema):
        return
    uuid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "follow_up_recalls",
        sa.Column("id", uuid, primary_key=True, nullable=False),
        sa.Column("consultation_id", uuid, sa.ForeignKey("consultations.id"), nullable=False, unique=True),
        sa.Column("patient_id", uuid, sa.ForeignKey("patients.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("appointment_id", uuid, sa.ForeignKey("appointments.id")),
        sa.Column("last_contacted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_contacted_by", uuid, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('NO_ANSWER', 'CALLED', 'BOOKED', 'DECLINED')",
                           name="ck_follow_up_recalls_status"),
    )
    op.create_index("ix_follow_up_recalls_patient_id", "follow_up_recalls", ["patient_id"])


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema != "public" and inspector.has_table("follow_up_recalls", schema=schema):
        op.drop_table("follow_up_recalls")
