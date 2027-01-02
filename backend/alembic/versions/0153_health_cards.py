"""HMS-R053: health cards, what each kind gives and the cards patients bought (tenant schemas only).

Adds three tables and the service kind ``card``. Downgrade is refused while a card was sold or put on the price list.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0153"
down_revision = "0152"
branch_labels = None
depends_on = None

CHECK = "ck_services_category"
KINDS = ("consultation", "lab", "procedure", "package", "pharmacy")
GIVES = "consultation_percent BETWEEN 0 AND 100 AND lab_percent BETWEEN 0 AND 100 AND free_consultations >= 0"


def _look():
    bind = op.get_bind()
    schema = bind.execute(sa.text("SELECT current_schema()")).scalar()
    inspector = sa.inspect(bind)
    tenant = schema != "public" and all(inspector.has_table(t, schema=schema) for t in ("services", "patients", "visits", "invoice_lines"))
    return tenant, lambda t: inspector.has_table(t, schema=schema)


def _times():
    when = sa.DateTime(timezone=True)
    return [sa.Column(name, when, nullable=False, server_default=sa.func.now()) for name in ("created_at", "updated_at")]


def _gives():
    return [sa.Column("consultation_percent", sa.Numeric(5, 2), nullable=False), sa.Column("lab_percent", sa.Numeric(5, 2), nullable=False),
            sa.Column("free_consultations", sa.Integer(), nullable=False)]


def _kinds(kinds) -> None:
    op.execute(f"ALTER TABLE services DROP CONSTRAINT IF EXISTS {CHECK}")
    op.create_check_constraint(CHECK, "services", "category IN (" + ", ".join(f"'{k}'" for k in kinds) + ")")


def upgrade() -> None:
    tenant, table = _look()
    if not tenant:
        return
    _kinds((*KINDS, "card"))
    if not table("card_terms"):
        op.create_table(
            "card_terms",
            sa.Column("service_id", sa.Uuid(), sa.ForeignKey("services.id"), primary_key=True),
            sa.Column("months", sa.Integer(), nullable=False), *_gives(), *_times(),
            sa.CheckConstraint(GIVES, name="ck_card_terms_gives"), sa.CheckConstraint("months BETWEEN 1 AND 120", name="ck_card_terms_months"))
    if not table("patient_cards"):
        op.create_table(
            "patient_cards",
            sa.Column("id", sa.Uuid(), primary_key=True),
            *(sa.Column(name, sa.Uuid(), sa.ForeignKey(f"{other}.id"), nullable=False, unique=name == "invoice_line_id") for name, other in (
                ("patient_id", "patients"), ("visit_id", "visits"), ("service_id", "services"), ("invoice_line_id", "invoice_lines"))),
            sa.Column("name", sa.String(200), nullable=False),
            sa.Column("valid_from", sa.Date(), nullable=False), sa.Column("valid_until", sa.Date(), nullable=False),
            *_gives(), sa.Column("sold_by", sa.Uuid(), nullable=False), *_times(), sa.CheckConstraint(GIVES, name="ck_patient_cards_gives"))
        op.create_index("ix_patient_cards_patient_id", "patient_cards", ["patient_id"])
    if not table("patient_card_visits"):
        op.create_table(
            "patient_card_visits",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("patient_card_id", sa.Uuid(), sa.ForeignKey("patient_cards.id"), nullable=False),
            sa.Column("visit_id", sa.Uuid(), sa.ForeignKey("visits.id"), nullable=False, unique=True), *_times())
        op.create_index("ix_patient_card_visits_patient_card_id", "patient_card_visits", ["patient_card_id"])


def downgrade() -> None:
    tenant, table = _look()
    if not tenant or not table("patient_cards"):
        return
    if op.get_bind().execute(sa.text("SELECT 1 FROM services WHERE category = 'card' LIMIT 1")).first():
        raise RuntimeError("Health cards are on the price list; downgrade would lose them")
    for name in ("patient_card_visits", "patient_cards", "card_terms"):
        op.drop_table(name)
    _kinds(KINDS)
