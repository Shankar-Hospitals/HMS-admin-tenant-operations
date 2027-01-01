"""A-33 (HMS-R053): the days whose books were handed to Tally, with the amounts as they were handed over."""
import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TallyDay(Base):
    __tablename__ = "tally_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    amounts: Mapped[dict] = mapped_column(JSONB, nullable=False)        # {voucher: {ledger key: amount as text, debit positive}}
    made_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    made_by: Mapped[uuid.UUID] = mapped_column(nullable=False)


__all__ = ["TallyDay"]
