"""HMS-R022: store managers may read the medicine list (public schema only).

They raise purchase orders, and the list of medicines on that page was refused. The permission opens the medicine
product list only: every other master list also checks the role. Downgrade removes the grant. No tenant data changes.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text

revision = "0136"
down_revision = "0135"
branch_labels = None
depends_on = None

ROLE = "store_manager"
PERMISSIONS = ("PHARMACY_MASTER_VIEW",)


def _public_ready(bind) -> bool:
    if bind.execute(text("SELECT current_schema()")).scalar() != "public":
        return False
    inspector = sa.inspect(bind)
    return inspector.has_table("permissions", schema="public") and inspector.has_table("role_permissions", schema="public")


def upgrade() -> None:
    bind = op.get_bind()
    if not _public_ready(bind):
        return
    for code in PERMISSIONS:
        bind.execute(text("""
            INSERT INTO public.role_permissions (role, permission_id)
            SELECT :role, id FROM public.permissions WHERE code = :code
            ON CONFLICT (role, permission_id) DO NOTHING
        """), {"role": ROLE, "code": code})


def downgrade() -> None:
    bind = op.get_bind()
    if not _public_ready(bind):
        return
    bind.execute(text("""
        DELETE FROM public.role_permissions
        WHERE role = :role AND permission_id IN (SELECT id FROM public.permissions WHERE code = ANY(:codes))
    """), {"role": ROLE, "codes": list(PERMISSIONS)})
