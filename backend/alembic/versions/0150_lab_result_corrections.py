"""HMS-R050: corrections of verified lab results, and which version a result is (tenant schemas only).

Adds one table and two columns. Downgrade is refused while a correction is recorded: that history must not be lost.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0150"
down_revision = "0149"
branch_labels = None
depends_on = None

TABLE = "lab_result_corrections"


def _here() -> tuple[bool, sa.engine.reflection.Inspector, str]:
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    return schema != "public" and inspector.has_table("lab_results", schema=schema), inspector, schema


def upgrade() -> None:
    tenant, inspector, schema = _here()
    if not tenant:
        return
    when = sa.DateTime(timezone=True)
    columns = {c["name"] for c in inspector.get_columns("lab_results", schema=schema)}
    if "revision" not in columns:
        op.add_column("lab_results", sa.Column("revision", sa.Integer(), nullable=False, server_default=sa.text("1")))
    if "corrected_at" not in columns:
        op.add_column("lab_results", sa.Column("corrected_at", when, nullable=True))
    if inspector.has_table(TABLE, schema=schema):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("lab_order_id", sa.Uuid(), sa.ForeignKey("lab_orders.id"), nullable=False),
        sa.Column("results", postgresql.JSONB(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("marked_critical", postgresql.JSONB(), nullable=True),
        sa.Column("reason", sa.String(500), nullable=False),
        sa.Column("entered_by_user_id", sa.Uuid(), nullable=False),
        sa.Column("entered_at", when, nullable=False, server_default=sa.func.now()),
        sa.Column("verified_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("verified_at", when, nullable=True),
        sa.Column("withdrawn_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("withdrawn_at", when, nullable=True),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.CheckConstraint("verified_at IS NULL OR withdrawn_at IS NULL", name="ck_lab_result_corrections_end"),
    )
    op.create_index("ix_lab_result_corrections_lab_order_id", TABLE, ["lab_order_id"])
    op.create_index("uq_lab_result_corrections_open", TABLE, ["lab_order_id"], unique=True,
                    postgresql_where=sa.text("verified_at IS NULL AND withdrawn_at IS NULL"))


def downgrade() -> None:
    tenant, inspector, schema = _here()
    if not tenant or not inspector.has_table(TABLE, schema=schema):
        return
    if op.get_bind().execute(sa.text(f"SELECT 1 FROM {TABLE} LIMIT 1")).first():
        raise RuntimeError("Lab results were corrected; going back would lose the earlier results. Export them first.")
    op.drop_table(TABLE)
    op.drop_column("lab_results", "corrected_at")
    op.drop_column("lab_results", "revision")
