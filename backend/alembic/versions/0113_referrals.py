"""A-18: referrals (tenant schemas only).

``referrals``: internal cross-consults (to a doctor here, with the linked appointment) and external referrals
(letter PDF). Numbered ``REF-000001`` per hospital from ``referral_number_seq``. Downgrade drops both.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0113"
down_revision = "0112"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def _uuid(name: str, nullable: bool = True, **kw) -> sa.Column:
    return sa.Column(name, postgresql.UUID(as_uuid=True), nullable=nullable, **kw)


def upgrade() -> None:
    bind = op.get_bind()
    if _schema(bind) == "public" or sa.inspect(bind).has_table("referrals", schema=_schema(bind)):
        return
    op.execute("CREATE SEQUENCE IF NOT EXISTS referral_number_seq")
    op.create_table(
        "referrals",
        _uuid("id", primary_key=True, nullable=False),
        sa.Column("referral_number", sa.String(20), nullable=False, unique=True),
        _uuid("visit_id", nullable=False),
        _uuid("patient_id", nullable=False),
        _uuid("from_doctor_id"),
        sa.Column("kind", sa.String(10), nullable=False),
        _uuid("to_doctor_id"),
        _uuid("to_department_id"),
        sa.Column("external_doctor_name", sa.String(255)),
        sa.Column("external_facility", sa.String(255)),
        sa.Column("external_specialty", sa.String(255)),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("clinical_summary", sa.Text()),
        sa.Column("urgency", sa.String(10), nullable=False, server_default="routine"),
        sa.Column("status", sa.String(10), nullable=False, server_default="REFERRED"),
        _uuid("appointment_id", unique=True),
        _uuid("created_by"),
        sa.Column("seen_at", sa.DateTime(timezone=True)),
        sa.Column("cancelled_at", sa.DateTime(timezone=True)),
        _uuid("cancelled_by"),
        sa.Column("cancel_reason", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["visit_id"], ["visits.id"]),
        sa.ForeignKeyConstraint(["patient_id"], ["patients.id"]),
        sa.ForeignKeyConstraint(["from_doctor_id"], ["doctors.id"]),
        sa.ForeignKeyConstraint(["to_doctor_id"], ["doctors.id"]),
        sa.ForeignKeyConstraint(["to_department_id"], ["departments.id"]),
        sa.ForeignKeyConstraint(["appointment_id"], ["appointments.id"]),
        sa.CheckConstraint("kind IN ('internal', 'external')", name="ck_referrals_kind"),
        sa.CheckConstraint("status IN ('REFERRED', 'BOOKED', 'SEEN', 'CANCELLED')", name="ck_referrals_status"),
        sa.CheckConstraint("urgency IN ('routine', 'urgent')", name="ck_referrals_urgency"),
        sa.CheckConstraint("kind = 'external' OR to_doctor_id IS NOT NULL", name="ck_referrals_internal_doctor"),
    )
    op.create_index("ix_referrals_visit_id", "referrals", ["visit_id"])
    op.create_index("ix_referrals_patient_id", "referrals", ["patient_id"])
    op.create_index("ix_referrals_to_doctor_id", "referrals", ["to_doctor_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if _schema(bind) == "public" or not sa.inspect(bind).has_table("referrals", schema=_schema(bind)):
        return
    op.drop_table("referrals")
    op.execute("DROP SEQUENCE IF EXISTS referral_number_seq")
