"""A-59: pictures doctors may show on the patient screen, once a doctor has approved them."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class PatientPicture(Base, TimestampMixin):
    __tablename__ = "patient_pictures"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING', 'APPROVED', 'RETIRED')", name="ck_patient_pictures_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    # Codes without the dot, e.g. ["M17", "K802"]; each also covers every longer code that starts with it.
    icd10_codes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    source: Mapped[str] = mapped_column(String(300), nullable=False)
    licence: Mapped[str] = mapped_column(String(200), nullable=False)
    credit: Mapped[Optional[str]] = mapped_column(String(300))   # shown under the picture
    storage_key: Mapped[str] = mapped_column(String(200), nullable=False)
    content_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    uploaded_by: Mapped[uuid.UUID] = mapped_column(nullable=False)
    approved_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
