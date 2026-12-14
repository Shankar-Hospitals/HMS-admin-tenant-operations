"""A-46: doctor registration number and council (tenant schemas only).

``doctors.registration_number`` (e.g. a state medical council or NMC number) and ``registration_council``,
both nullable for existing doctors. Printed on prescriptions, referral letters and the Schedule H/H1/X
register. Downgrade drops both columns.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0115"
down_revision = "0114"
branch_labels = None
depends_on = None

_COLUMNS = (("registration_number", 50), ("registration_council", 100))


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def _existing(bind) -> set[str]:
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("doctors", schema=schema):
        return set()
    return {c["name"] for c in inspector.get_columns("doctors", schema=schema)} | {"__doctors__"}


def upgrade() -> None:
    existing = _existing(op.get_bind())
    if "__doctors__" not in existing:
        return
    for name, length in _COLUMNS:
        if name not in existing:
            op.add_column("doctors", sa.Column(name, sa.String(length), nullable=True))


def downgrade() -> None:
    existing = _existing(op.get_bind())
    for name, _length in _COLUMNS:
        if name in existing:
            op.drop_column("doctors", name)
