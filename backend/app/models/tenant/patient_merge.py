"""A-52: a record of one patient merge, with the rows it moved so an admin can undo it."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

MERGE_STATUSES = ("MERGED", "UNDONE")


class PatientMerge(Base, TimestampMixin):
    __tablename__ = "patient_merges"
    __table_args__ = (
        CheckConstraint("status IN ('MERGED', 'UNDONE')", name="ck_patient_merges_status"),
        CheckConstraint("source_patient_id <> target_patient_id", name="ck_patient_merges_distinct"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    source_patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    target_patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    source_uhid: Mapped[str] = mapped_column(String(20), nullable=False)
    target_uhid: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    # {table: [row ids moved]}; "patient_allergies_deactivated" lists the duplicate's allergies switched off
    moved: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="MERGED")
    merged_by: Mapped[uuid.UUID] = mapped_column(nullable=False)
    merged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    undone_by: Mapped[Optional[uuid.UUID]] = mapped_column()
    undone_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    undo_reason: Mapped[Optional[str]] = mapped_column(Text)
