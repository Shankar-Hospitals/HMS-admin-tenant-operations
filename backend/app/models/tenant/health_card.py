"""HMS-R053: health cards. Sold to one patient for a period; they lower later bills.

* ``CardTerms``: what a kind of card gives (a service of category ``card``; its price is on the price list).
* ``PatientCard``: one sale, with the terms of that day. Whether it is paid or taken back is read from its bill.
* ``PatientCardVisit``: a free consultation of the card, used by a visit; free again if the visit is cancelled.
"""
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

_GIVES = "consultation_percent BETWEEN 0 AND 100 AND lab_percent BETWEEN 0 AND 100 AND free_consultations >= 0"


class CardTerms(Base, TimestampMixin):
    __tablename__ = "card_terms"
    __table_args__ = (CheckConstraint(_GIVES, name="ck_card_terms_gives"), CheckConstraint("months BETWEEN 1 AND 120", name="ck_card_terms_months"))

    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id"), primary_key=True)
    months: Mapped[int] = mapped_column(Integer, nullable=False)
    consultation_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    lab_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    free_consultations: Mapped[int] = mapped_column(Integer, nullable=False)


class PatientCard(Base, TimestampMixin):
    __tablename__ = "patient_cards"
    __table_args__ = (CheckConstraint(_GIVES, name="ck_patient_cards_gives"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False)
    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id"), nullable=False)
    invoice_line_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoice_lines.id"), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_until: Mapped[date] = mapped_column(Date, nullable=False)      # the last day it counts
    consultation_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    lab_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    free_consultations: Mapped[int] = mapped_column(Integer, nullable=False)
    sold_by: Mapped[uuid.UUID] = mapped_column(nullable=False)


class PatientCardVisit(Base, TimestampMixin):
    __tablename__ = "patient_card_visits"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_card_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patient_cards.id"), nullable=False, index=True)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, unique=True)


__all__ = ["CardTerms", "PatientCard", "PatientCardVisit"]
