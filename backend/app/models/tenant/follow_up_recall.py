"""A-53: reception's outcome for one consultation's missed follow-up."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

RECALL_STATUSES = ("NO_ANSWER", "CALLED", "BOOKED", "DECLINED")
OPEN_RECALL_STATUSES = ("NO_ANSWER", "CALLED")


class FollowUpRecall(Base, TimestampMixin):
    __tablename__ = "follow_up_recalls"
    __table_args__ = (
        CheckConstraint("status IN ('NO_ANSWER', 'CALLED', 'BOOKED', 'DECLINED')", name="ck_follow_up_recalls_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    consultation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("consultations.id"), nullable=False, unique=True)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    appointment_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("appointments.id"))
    last_contacted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_contacted_by: Mapped[uuid.UUID] = mapped_column(nullable=False)
