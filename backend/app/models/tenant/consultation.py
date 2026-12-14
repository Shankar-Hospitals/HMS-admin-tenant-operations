from typing import Optional, List
import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Consultation(Base, TimestampMixin):
    __tablename__ = "consultations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, unique=True, index=True)
    uhid: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    chief_complaint: Mapped[Optional[str]] = mapped_column(Text)
    history: Mapped[Optional[str]] = mapped_column(Text)
    examination: Mapped[Optional[str]] = mapped_column(Text)
    # A-47: working diagnosis before investigations; same shape as diagnosis_icd10
    provisional_diagnosis_icd10: Mapped[Optional[List[dict]]] = mapped_column(JSONB, default=None)
    # Final diagnosis (A-47). e.g. [{"code": "J06.9", "description": "Acute upper respiratory infection"}].
    # MIS, ICD-10 search and the prescription PDF use this list.
    diagnosis_icd10: Mapped[Optional[List[dict]]] = mapped_column(JSONB, default=None)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    advice: Mapped[Optional[str]] = mapped_column(Text)   # A-47: printed on the prescription PDF
    follow_up_date: Mapped[Optional[date]] = mapped_column(Date)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    amended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)


class ConsultationVersion(Base):
    """A-47: immutable snapshot of a consultation, taken when it is completed (version 1) and after each
    amendment (version 2, 3, ...). Earlier text is never overwritten."""
    __tablename__ = "consultation_versions"
    __table_args__ = (UniqueConstraint("consultation_id", "version", name="uq_consultation_versions_version"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    consultation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("consultations.id", ondelete="CASCADE"),
                                                       nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    created_by_role: Mapped[Optional[str]] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
