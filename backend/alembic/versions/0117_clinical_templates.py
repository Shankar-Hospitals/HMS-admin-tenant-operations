"""A-28: doctor templates, favourites and order sets (tenant schemas only).

``clinical_templates``: kind (consultation | diagnosis | rx_set | order_set), name, owner doctor or shared
department, JSONB content. Downgrade drops the table.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0117"
down_revision = "0116"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("doctors", schema=schema) \
            or inspector.has_table("clinical_templates", schema=schema):
        return
    op.create_table(
        "clinical_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("owner_doctor_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("doctors.id")),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("departments.id")),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("kind IN ('consultation', 'diagnosis', 'rx_set', 'order_set')",
                           name="ck_clinical_templates_kind"),
    )
    op.create_index("ix_clinical_templates_kind", "clinical_templates", ["kind"])
    op.create_index("ix_clinical_templates_owner_doctor_id", "clinical_templates", ["owner_doctor_id"])
    op.create_index("ix_clinical_templates_department_id", "clinical_templates", ["department_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if _schema(bind) == "public" or not sa.inspect(bind).has_table("clinical_templates", schema=_schema(bind)):
        return
    op.drop_table("clinical_templates")
