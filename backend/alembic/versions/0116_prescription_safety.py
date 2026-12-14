"""A-26: drug–allergy warnings at prescribing (tenant schemas only).

``prescription_items.safety_warnings`` (JSONB) and ``safety_override_reason``: what was flagged at prescribing and
the doctor's reason for prescribing anyway. Downgrade drops both columns. (Drug–drug interactions wait until the
hospital chooses a data source.)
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
