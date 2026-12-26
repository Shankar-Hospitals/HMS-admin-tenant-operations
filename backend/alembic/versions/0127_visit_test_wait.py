"""A-61: "Waiting for test" during a consultation (tenant schemas only).

``visits.sent_for_test_at`` / ``sent_for_test_note``: set while the patient is away for an ECG, lab test or other
immediate test, cleared when the doctor calls them back in. The visit stays IN_CONSULTATION. Existing visits get
NULL (not waiting). Downgrade drops both columns.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0127"
down_revision = "0126"
branch_labels = None
depends_on = None

COLUMNS = {
    "sent_for_test_at": sa.DateTime(timezone=True),
    "sent_for_test_note": sa.String(200),
}


def _existing() -> set[str] | None:
    """Column names of this tenant's visits table, or None outside a tenant schema."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("visits", schema=schema):
        return None
    return {c["name"] for c in inspector.get_columns("visits", schema=schema)}


def upgrade() -> None:
    existing = _existing()
    if existing is None:
        return
    for name, type_ in COLUMNS.items():
        if name not in existing:
            op.add_column("visits", sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    existing = _existing()
    if existing is None:
        return
    for name in COLUMNS:
        if name in existing:
            op.drop_column("visits", name)
