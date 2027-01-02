"""A-32, answers of 2 January 2027: inside a check-up package a consultant gets an amount, or the usual fee less a percentage.

Adds ``services.package_doctor_less`` and ``patient_packages.doctor_less`` (as it was when the package was sold). Tenant schemas only.
Downgrade is refused while a percentage is in use.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0157"
down_revision = "0156"
branch_labels = None
depends_on = None

COLUMNS = (("services", "package_doctor_less"), ("patient_packages", "doctor_less"))


def _tables():
    """(table, column, is it there) for the tables of this schema; nothing in ``public``."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public":
        return
    for table, column in COLUMNS:
        if inspector.has_table(table, schema=schema):
            yield table, column, column in {c["name"] for c in inspector.get_columns(table, schema=schema)}


def upgrade() -> None:
    for table, column, there in list(_tables()):
        if not there:
            op.add_column(table, sa.Column(column, sa.Numeric(5, 2), nullable=True))


def downgrade() -> None:
    present = [(t, c) for t, c, there in _tables() if there]
    for table, column in present:
        if op.get_bind().execute(sa.text(f"SELECT 1 FROM {table} WHERE {column} IS NOT NULL LIMIT 1")).first():
            raise RuntimeError("A package gives the doctor a percentage; downgrade would lose it")
    for table, column in present:
        op.drop_column(table, column)
