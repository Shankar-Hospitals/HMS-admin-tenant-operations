from typing import Optional
import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


LAB_STATUS_TRANSITIONS = {
    "ordered": {"sample_pending"},
    "sample_pending": {"sample_collected"},
    "sample_collected": {"processing"},
    "processing": {"result_ready"},
    "result_ready": {"verified"},
    "verified": {"completed"},
    "completed": set(),
    "rejected": {"sample_pending"},
}


def can_transition_lab_order(current_status: str, new_status: str) -> bool:
    return new_status in LAB_STATUS_TRANSITIONS.get(current_status, set())


class LabOrder(Base):
    __tablename__ = "lab_orders"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    facility_id: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True, index=True)
    uhid: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    # e.g. [{"test": "CBC", "notes": "fasting required"}]
    tests: Mapped[Optional[list]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True, default="ordered")
    # status: ordered | sample_pending | sample_collected | processing | result_ready | verified | completed | rejected
    #         | cancelled (HMS-R070: the patient does not want the tests; set at the billing desk only)
    ordered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
    sample_collected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    processing_started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    result_ready_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    cancel_reason: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    # A-31: the tests of a check-up package, paid with the package's bill
    patient_package_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("patient_packages.id", name="fk_lab_orders_patient_package", use_alter=True), nullable=True)


class LabResult(Base):
    __tablename__ = "lab_results"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    lab_order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_orders.id"), nullable=False, index=True)
    uhid: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    results: Mapped[Optional[dict]] = mapped_column(JSONB)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    critical_flags: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # HMS-R017: {result key: {"level": "critical" | "abnormal" | "unchecked", "direction", "limit", "source"}}
    flags: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # HMS-R016: where staff open the report file (LabReportFile), or null
    report_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reported_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    verified_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # HMS-R050: 1, and one more for every correction after verification (LabResultCorrection)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    corrected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
