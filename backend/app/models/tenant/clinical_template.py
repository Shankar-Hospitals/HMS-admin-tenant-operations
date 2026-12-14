"""Doctor templates, favourites and order sets (A-28).

One table for four kinds, each with its own ``content`` shape (validated in ``app.schemas.clinical_template``):

* ``consultation`` — prefilled chief complaint, history, examination, notes;
* ``diagnosis`` — a favourite ICD-10 code;
* ``rx_set`` — a named list of prescription items;
* ``order_set`` — lab tests and a follow-up interval.

Scope: ``owner_doctor_id`` set → the doctor's own; otherwise shared with ``department_id``'s doctors, or with
every doctor when both are empty. Doctors manage their own; hospital admins manage the shared ones.
"""
import uuid
from typing import Any, Optional

from sqlalchemy import Boolean, CheckConstraint, ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

TEMPLATE_KINDS = ("consultation", "diagnosis", "rx_set", "order_set")


class ClinicalTemplate(Base, TimestampMixin):
    __tablename__ = "clinical_templates"
    __table_args__ = (
        CheckConstraint("kind IN ('consultation', 'diagnosis', 'rx_set', 'order_set')", name="ck_clinical_templates_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    kind: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    owner_doctor_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("doctors.id"), nullable=True, index=True)
    department_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("departments.id"), nullable=True, index=True)
    content: Mapped[Any] = mapped_column(JSONB, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
