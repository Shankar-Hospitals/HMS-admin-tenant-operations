"""HMS-R002: prescription version history (tenant schemas only).

* ``prescription_versions``: one immutable snapshot when the consultation is completed and one per amendment.
  Prescriptions of visits that are already completed get a version from their current content, with the author
  unknown, so history starts from today's text.
* ``prescription_items.superseded_at``: an amendment keeps the replaced lines (a cancelled dispense may point to
  them) and marks them, instead of deleting them.

Downgrade deletes the marked lines that no dispense points to, unmarks nothing else, and drops the table and the
column (the history is lost). It refuses to run while a dispense still points to a marked line, because that line
would silently become part of the prescription again.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0128"
down_revision = "0127"
branch_labels = None
depends_on = None


def _tenant_inspector(bind):
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("prescriptions", schema=schema):
        return schema, None
    return schema, inspector


def upgrade() -> None:
    bind = op.get_bind()
    schema, inspector = _tenant_inspector(bind)
    if inspector is None:
        return
    columns = {c["name"] for c in inspector.get_columns("prescription_items", schema=schema)}
    if "superseded_at" not in columns:
        op.add_column("prescription_items", sa.Column("superseded_at", sa.DateTime(timezone=True)))
    if inspector.has_table("prescription_versions", schema=schema):
        return
    op.create_table(
        "prescription_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("prescription_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("prescriptions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("reason", sa.Text()),
        sa.Column("created_by", postgresql.UUID(as_uuid=True)),
        sa.Column("created_by_role", sa.String(50)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("prescription_id", "version", name="uq_prescription_versions_version"),
    )
    op.create_index("ix_prescription_versions_prescription_id", "prescription_versions", ["prescription_id"])
    op.execute(sa.text("""
        INSERT INTO prescription_versions (id, prescription_id, version, snapshot, reason, created_at)
        SELECT gen_random_uuid(), p.id, COALESCE(p.version, 1),
               jsonb_build_object('medicines', COALESCE(p.medicines, '[]'::jsonb), 'instructions', p.instructions),
               'Recorded when version history was introduced',
               COALESCE(p.updated_at, p.created_at, now())
        FROM prescriptions p
        JOIN visits v ON v.id = p.visit_id
        WHERE upper(v.status) IN ('CONSULTATION_COMPLETED', 'CLOSED')
    """))


def downgrade() -> None:
    bind = op.get_bind()
    schema, inspector = _tenant_inspector(bind)
    if inspector is None:
        return
    columns = {c["name"] for c in inspector.get_columns("prescription_items", schema=schema)}
    if "superseded_at" in columns:
        if inspector.has_table("pharmacy_dispense_items", schema=schema):
            op.execute(sa.text("""
                DELETE FROM prescription_items i WHERE i.superseded_at IS NOT NULL
                AND NOT EXISTS (SELECT 1 FROM pharmacy_dispense_items d WHERE d.prescription_item_id = i.id)
            """))
        else:
            op.execute(sa.text("DELETE FROM prescription_items WHERE superseded_at IS NOT NULL"))
        left = bind.execute(sa.text(
            "SELECT count(*) FROM prescription_items WHERE superseded_at IS NOT NULL")).scalar()
        if left:
            raise RuntimeError(f"{left} replaced prescription lines are still referenced by a dispense in {schema}; "
                               "downgrading would put them back on the prescription")
        op.drop_column("prescription_items", "superseded_at")
    if inspector.has_table("prescription_versions", schema=schema):
        op.drop_table("prescription_versions")
