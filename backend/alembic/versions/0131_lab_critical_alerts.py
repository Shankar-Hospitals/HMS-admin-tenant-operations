"""HMS-R017: critical lab limits, result flags and critical result alerts (tenant schemas only).

``lab_test_master.critical_limits`` starts empty: the hospital's lab head sets the limits. Results saved earlier get
no flags. Downgrade drops the table and both columns; limits and acknowledgements are lost (the audit log keeps them).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0131"
down_revision = "0130"
branch_labels = None
depends_on = None

COLUMNS = (("lab_test_master", "critical_limits"), ("lab_results", "flags"))
UUID = postgresql.UUID(as_uuid=True)


def _tenant():
    """(schema, inspector), with inspector None outside a tenant schema."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    return schema, None if schema == "public" or not inspector.has_table("lab_orders", schema=schema) else inspector


def _has_column(inspector, schema, table, column) -> bool:
    return column in {c["name"] for c in inspector.get_columns(table, schema=schema)}


def upgrade() -> None:
    schema, inspector = _tenant()
    if inspector is None:
        return
    for table, column in COLUMNS:
        if not _has_column(inspector, schema, table, column):
            op.add_column(table, sa.Column(column, postgresql.JSONB(), nullable=True))
    if inspector.has_table("lab_critical_alerts", schema=schema):
        return
    op.create_table(
        "lab_critical_alerts",
        sa.Column("id", UUID, primary_key=True, nullable=False),
        sa.Column("lab_order_id", UUID, sa.ForeignKey("lab_orders.id"), nullable=False, unique=True),
        sa.Column("visit_id", UUID, sa.ForeignKey("visits.id"), nullable=False),
        sa.Column("values", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("confirmed_by_user_id", UUID, nullable=False),
        sa.Column("informed_name", sa.String(200)),
        sa.Column("informed_by_user_id", UUID),
        sa.Column("informed_at", sa.DateTime(timezone=True)),
        sa.Column("acknowledged_by_user_id", UUID),
        sa.Column("acknowledged_by_name", sa.String(255)),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("acknowledgement_note", sa.String(500)),
    )
    op.create_index("ix_lab_critical_alerts_visit_id", "lab_critical_alerts", ["visit_id"])
    op.create_index("ix_lab_critical_alerts_acknowledged_at", "lab_critical_alerts", ["acknowledged_at"])


def downgrade() -> None:
    schema, inspector = _tenant()
    if inspector is None:
        return
    if inspector.has_table("lab_critical_alerts", schema=schema):
        op.drop_table("lab_critical_alerts")
    for table, column in COLUMNS:
        if _has_column(inspector, schema, table, column):
            op.drop_column(table, column)
