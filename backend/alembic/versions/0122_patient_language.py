"""A-51: prescriptions in the patient's language (tenant schemas only).

``patients.preferred_language`` (ISO 639-1 code such as ``kn``; NULL means English) and ``display_translations``:
hospital-maintained display strings per language for medicines and the frequency, timing, route and label keys the
prescription PDF prints. The hospital's second language is a hospital setting (no column). Downgrade drops both.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0122"
down_revision = "0121"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public" or not inspector.has_table("patients", schema=schema):
        return
    columns = {c["name"] for c in inspector.get_columns("patients", schema=schema)}
    if "preferred_language" not in columns:
        op.add_column("patients", sa.Column("preferred_language", sa.String(10)))
    if not inspector.has_table("display_translations", schema=schema):
        op.create_table(
            "display_translations",
            sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("language", sa.String(10), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False),
            sa.Column("source_key", sa.String(200), nullable=False),
            sa.Column("text", sa.String(500), nullable=False),
            sa.Column("updated_by", postgresql.UUID(as_uuid=True)),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("kind IN ('medicine', 'frequency', 'timing', 'route', 'label')",
                               name="ck_display_translations_kind"),
            sa.UniqueConstraint("language", "kind", "source_key", name="uq_display_translations_key"),
        )


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    inspector = sa.inspect(bind)
    if schema == "public":
        return
    if inspector.has_table("display_translations", schema=schema):
        op.drop_table("display_translations")
    if inspector.has_table("patients", schema=schema):
        columns = {c["name"] for c in inspector.get_columns("patients", schema=schema)}
        if "preferred_language" in columns:
            op.drop_column("patients", "preferred_language")
