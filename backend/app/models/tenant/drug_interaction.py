"""Hospital-maintained drug–drug interaction table (A-26).

Each row pairs two subjects, each a generic name or a therapeutic class (stored normalised: lower case,
single spaces), with a severity. Pharmacists and hospital admins maintain it; a licensed interaction
database can replace it later behind ``app.services.prescription_safety``.
"""
import uuid
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

INTERACTION_SEVERITIES = ("minor", "moderate", "major", "contraindicated")
BLOCKING_SEVERITIES = frozenset({"major", "contraindicated"})


class DrugInteraction(Base, TimestampMixin):
    __tablename__ = "drug_interactions"
    __table_args__ = (
        CheckConstraint("severity IN ('minor', 'moderate', 'major', 'contraindicated')",
                        name="ck_drug_interactions_severity"),
        CheckConstraint("subject_a < subject_b", name="ck_drug_interactions_ordered"),
        Index("uq_drug_interactions_active_pair", "subject_a", "subject_b", unique=True,
              postgresql_where=text("is_active"), sqlite_where=text("is_active")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    subject_a: Mapped[str] = mapped_column(String(200), nullable=False)
    subject_b: Mapped[str] = mapped_column(String(200), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
