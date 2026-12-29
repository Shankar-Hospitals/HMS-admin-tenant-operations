"""HMS-R018: one sample taken for a lab order. A rejected sample stays, and the next one points at it."""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class LabSample(Base):
    __tablename__ = "lab_samples"
    __table_args__ = (
        UniqueConstraint("number", name="uq_lab_samples_number"),
        UniqueConstraint("lab_order_id", "attempt", name="uq_lab_samples_attempt"),
        CheckConstraint("rejected_at IS NULL OR rejection_reason IS NOT NULL", name="ck_lab_samples_reason"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    lab_order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("lab_orders.id"), nullable=False)
    number: Mapped[int] = mapped_column(BigInteger, Identity(), nullable=False)     # written on the tube as S-000123
    attempt: Mapped[int] = mapped_column(Integer, nullable=False)
    replaces_sample_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("lab_samples.id"))
    collected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    collected_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    rejected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    rejected_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    rejection_reason: Mapped[Optional[str]] = mapped_column(String(500))

    @property
    def label(self) -> str:
        return f"S-{self.number:06d}"
