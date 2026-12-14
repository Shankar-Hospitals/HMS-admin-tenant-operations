from typing import Optional
import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class PrescriptionItem(Base):
    __tablename__ = "prescription_items"
    __table_args__ = {"extend_existing": True}

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    prescription_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("prescriptions.id"), nullable=False, index=True)
    medicine_master_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("medicine_master.id"), nullable=True, index=True)
    medicine_product_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("medicine_products.id"), nullable=True, index=True)
    generic_name_snapshot: Mapped[Optional[str]] = mapped_column(String(200))
    brand_name_snapshot: Mapped[Optional[str]] = mapped_column(String(200))
    strength_snapshot: Mapped[Optional[str]] = mapped_column(String(100))
    dosage_form_snapshot: Mapped[Optional[str]] = mapped_column(String(100))
    route_snapshot: Mapped[Optional[str]] = mapped_column(String(50))
    medicine: Mapped[str] = mapped_column(String(200), nullable=False)
    strength: Mapped[Optional[str]] = mapped_column(String(100))
    dose: Mapped[Optional[str]] = mapped_column(String(100))
    route: Mapped[Optional[str]] = mapped_column(String(50), default="oral")
    frequency: Mapped[Optional[str]] = mapped_column(String(50))
    duration: Mapped[Optional[str]] = mapped_column(String(80))
    quantity: Mapped[Optional[str]] = mapped_column(String(50))
    auto_quantity: Mapped[Optional[str]] = mapped_column(String(50))
    final_quantity: Mapped[Optional[str]] = mapped_column(String(50))
    quantity_override_flag: Mapped[bool] = mapped_column(default=False, nullable=False)
    quantity_override_reason: Mapped[Optional[str]] = mapped_column(Text)
    no_substitution: Mapped[bool] = mapped_column(default=False, nullable=False)
    no_substitution_reason: Mapped[Optional[str]] = mapped_column(Text)
    dosage_form: Mapped[Optional[str]] = mapped_column(String(100))
    timing_relative_to_food: Mapped[Optional[str]] = mapped_column(String(50))
    instructions: Mapped[Optional[str]] = mapped_column(Text)
    # A-26: allergy and interaction warnings found when the item was prescribed, and the doctor's reason
    # for prescribing anyway (required for blocking warnings).
    safety_warnings: Mapped[Optional[list]] = mapped_column(JSONB)
    safety_override_reason: Mapped[Optional[str]] = mapped_column(Text)

    prescription: Mapped["Prescription"] = relationship(back_populates="items")


class Prescription(Base, TimestampMixin):
    __tablename__ = "prescriptions"
    __table_args__ = {"extend_existing": True}

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    consultation_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("consultations.id"), nullable=True, index=True)
    doctor_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("doctors.id"), nullable=True, index=True)
    uhid: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="finalized")
    version: Mapped[int] = mapped_column(nullable=False, default=1)
    # Legacy compatibility for downstream code that still expects a medicine list JSON payload.
    medicines: Mapped[Optional[list]] = mapped_column(JSONB)
    instructions: Mapped[Optional[str]] = mapped_column(Text)

    items: Mapped[list[PrescriptionItem]] = relationship(
        back_populates="prescription",
        cascade="all, delete-orphan",
    )
