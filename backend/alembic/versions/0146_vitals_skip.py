"""HMS-R045: a patient sent to the doctor without pre-vitals (tenant schemas only).

``visits.vitals_skipped_at``, ``vitals_skipped_by``, ``vitals_skip_reason`` and ``vitals_skip_note``; NULL for every
earlier visit. Downgrade drops the columns; the audit log keeps who skipped the vitals and why.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0146"
down_revision = "0145"
branch_labels = None
depends_on = None

TABLE = "visits"


def _columns() -> list[sa.Column]:
    return [sa.Column("vitals_skipped_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("vitals_skipped_by", sa.Uuid(), nullable=True),
            sa.Column("vitals_skip_reason", sa.String(20), nullable=True),
            sa.Column("vitals_skip_note", sa.String(500), nullable=True)]


def _present() -> set[str] | None:
    """The table's columns, or None when this run is not for a hospital's schema."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table(TABLE, schema=schema):
        return None
    return {c["name"] for c in inspector.get_columns(TABLE, schema=schema)}


def upgrade() -> None:
    present = _present()
    if present is None:
        return
    for column in _columns():
        if column.name not in present:
            op.add_column(TABLE, column)


def downgrade() -> None:
    present = _present()
    if present is None:
        return
    for column in reversed(_columns()):
        if column.name in present:
            op.drop_column(TABLE, column.name)
