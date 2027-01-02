"""HMS-R051 (A-42): a waiting time of its own for pharmacy, lab and billing (tenant schemas only).

``patient_route_configurations.destination``: empty for the general time of a branch or the hospital.
Downgrade drops the column and the departments' own times; the general times stay.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0151"
down_revision = "0150"
branch_labels = None
depends_on = None

TABLE = "patient_route_configurations"
CHECK = "ck_patient_route_config_destination"
EARLIER = "uq_patient_route_config_tenant_facility"      # one row per branch: no room for a department's own
PER_BRANCH = "uq_patient_route_config_branch"
PER_DEPARTMENT = "uq_patient_route_config_department"


def _state() -> tuple[bool, bool]:
    """(the table is in this schema, the column exists)."""
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table(TABLE, schema=schema):
        return False, False
    return True, "destination" in {c["name"] for c in inspector.get_columns(TABLE, schema=schema)}


def upgrade() -> None:
    present, exists = _state()
    if not present:
        return
    if not exists:
        op.add_column(TABLE, sa.Column("destination", sa.String(20), nullable=True))
        op.create_check_constraint(CHECK, TABLE, "destination IS NULL OR (destination IN ('PHARMACY', 'LAB', 'BILLING') AND facility_id IS NOT NULL)")
    # Also when the column is there: running every migration again brings the earlier index back (0093).
    op.drop_index(EARLIER, table_name=TABLE, if_exists=True)
    op.create_index(PER_BRANCH, TABLE, ["tenant_id", "facility_id"], unique=True, if_not_exists=True,
                    postgresql_where=sa.text("facility_id IS NOT NULL AND destination IS NULL"))
    op.create_index(PER_DEPARTMENT, TABLE, ["tenant_id", "facility_id", "destination"], unique=True, if_not_exists=True,
                    postgresql_where=sa.text("destination IS NOT NULL"))


def downgrade() -> None:
    present, exists = _state()
    if not present or not exists:
        return
    op.execute(f"DELETE FROM {TABLE} WHERE destination IS NOT NULL")
    op.drop_index(PER_DEPARTMENT, table_name=TABLE, if_exists=True)
    op.drop_index(PER_BRANCH, table_name=TABLE, if_exists=True)
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.drop_column(TABLE, "destination")
    op.create_index(EARLIER, TABLE, ["tenant_id", "facility_id"], unique=True, if_not_exists=True,
                    postgresql_where=sa.text("facility_id IS NOT NULL"))
