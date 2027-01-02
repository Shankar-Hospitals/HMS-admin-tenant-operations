"""HMS-R056: a correction of stock that one person asks for and another one decides."""
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class StockAdjustmentRequest(Base):
    __tablename__ = "stock_adjustment_requests"
    __table_args__ = (
        CheckConstraint("quantity <> 0", name="ck_stock_adjustment_requests_quantity"),
        CheckConstraint("status IN ('PENDING', 'APPROVED', 'REJECTED', 'WITHDRAWN')", name="ck_stock_adjustment_requests_status"),
        CheckConstraint("status <> 'APPROVED' OR decided_by <> requested_by", name="ck_stock_adjustment_requests_two_people"),
        Index("uq_stock_adjustment_requests_waiting", "inventory_batch_id", unique=True,
              postgresql_where=text("status = 'PENDING'"), sqlite_where=text("status = 'PENDING'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    facility_id: Mapped[uuid.UUID] = mapped_column(nullable=False, index=True)
    pharmacy_location_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pharmacy_locations.id"), nullable=False)
    medicine_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    inventory_batch_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("inventory_batches.id"), nullable=False)
    reference_id: Mapped[uuid.UUID] = mapped_column(nullable=False, unique=True)     # from the client, so a repeat counts once
    quantity: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)        # signed
    balance_when_asked: Mapped[Decimal] = mapped_column(Numeric(12, 3), nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    requested_by: Mapped[uuid.UUID] = mapped_column(nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    decision_note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    stock_transaction_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("stock_transactions.id"), nullable=True)
