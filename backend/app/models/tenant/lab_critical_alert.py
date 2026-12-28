"""HMS-R017: a verified lab result beyond a critical limit, until a doctor has seen it."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LabCriticalAlert(Base):
    __tablename__ = "lab_critical_alerts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    lab_order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_orders.id"), nullable=False, unique=True)
    # The doctor to alert is the visit's current doctor, so the alert follows a hand-over.
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    # [{"key", "test_name", "value", "unit", "direction": "low" | "high" | null, "limit", "source": "limits" | "staff"}]
    values: Mapped[list] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    confirmed_by_user_id: Mapped[uuid.UUID] = mapped_column(nullable=False)   # who confirmed the values are right
    # Told by phone, e.g. the doctor is not at a screen. The doctor still acknowledges.
    informed_name: Mapped[Optional[str]] = mapped_column(String(200))
    informed_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    informed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    acknowledged_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    acknowledged_by_name: Mapped[Optional[str]] = mapped_column(String(255))
    acknowledged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), index=True)
    acknowledgement_note: Mapped[Optional[str]] = mapped_column(String(500))
