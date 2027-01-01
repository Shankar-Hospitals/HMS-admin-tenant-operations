"""HMS-R053 (A-33): days handed to Tally (tenant schemas only). Downgrade is refused once a day was handed over."""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0155"
down_revision = "0154"
branch_labels = None
depends_on = None


def _look():
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    return schema != "public" and inspector.has_table("invoices", schema=schema), inspector.has_table("tally_days", schema=schema)


def upgrade() -> None:
    tenant, there = _look()
    if tenant and not there:
        op.create_table(
            "tally_days",
            sa.Column("day", sa.Date(), primary_key=True),
            sa.Column("amounts", JSONB(), nullable=False),
            sa.Column("made_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("made_by", sa.Uuid(), nullable=False),
        )


def downgrade() -> None:
    tenant, there = _look()
    if not tenant or not there:
        return
    if op.get_bind().execute(sa.text("SELECT 1 FROM tally_days LIMIT 1")).first():
        raise RuntimeError("Days were handed to Tally; downgrade would lose what was handed over")
    op.drop_table("tally_days")
