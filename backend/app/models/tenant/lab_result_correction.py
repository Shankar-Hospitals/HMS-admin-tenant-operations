"""HMS-R050: a correction of verified lab results. The results that were replaced stay in ``before``."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LabResultCorrection(Base):
    __tablename__ = "lab_result_corrections"
    __table_args__ = (
        Index("uq_lab_result_corrections_open", "lab_order_id", unique=True,
              postgresql_where=text("verified_at IS NULL AND withdrawn_at IS NULL"),
              sqlite_where=text("verified_at IS NULL AND withdrawn_at IS NULL")),
        CheckConstraint("verified_at IS NULL OR withdrawn_at IS NULL", name="ck_lab_result_corrections_end"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    lab_order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_orders.id"), nullable=False, index=True)
    results: Mapped[dict] = mapped_column(JSONB, nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text)
    marked_critical: Mapped[Optional[dict]] = mapped_column(JSONB)     # what the lab marks critical by hand
    reason: Mapped[str] = mapped_column(String(500), nullable=False)
    entered_by_user_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    entered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    verified_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    withdrawn_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    withdrawn_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    # {"results", "notes", "flags", "reported_by", "reported_at", "verified_by", "verified_at"}, kept when it is verified
    before: Mapped[Optional[dict]] = mapped_column(JSONB)
