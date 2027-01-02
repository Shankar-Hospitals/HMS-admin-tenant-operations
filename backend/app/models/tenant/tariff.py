"""A-13: service/tariff master and rate plans (tenant schema).

* ``rate_plans`` — general, corporate, staff, senior, insurance… Exactly one active plan is the default
  (``is_default``, code ``GENERAL`` when seeded); every lookup falls back to it.
* ``services`` — what the hospital charges for. A consultation service may be linked to a doctor and a lab
  service to a Lab Test Master row (one service each); the legacy ``doctors.consultation_fee`` and
  ``lab_test_master.price`` columns remain for compatibility and are kept in step with the general price.
* ``service_prices`` — price of a service under a rate plan, for one facility (or all facilities when
  ``facility_id`` is NULL), valid from ``effective_from`` to ``effective_to`` inclusive (NULL = open-ended).
  Periods for the same service × plan × facility must not overlap (checked in ``app.services.tariff``).
"""
import uuid
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Index, Integer, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

RATE_PLAN_TYPES = ("general", "corporate", "staff", "senior", "insurance", "other")
SERVICE_CATEGORIES = ("consultation", "lab", "procedure", "package", "pharmacy", "card")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


class RatePlan(Base, TimestampMixin):
    __tablename__ = "rate_plans"
    __table_args__ = (
        CheckConstraint(_in("plan_type", RATE_PLAN_TYPES), name="ck_rate_plans_type"),
        CheckConstraint("is_active OR NOT is_default", name="ck_rate_plans_default_is_active"),
        Index("uq_rate_plans_single_default", "is_default", unique=True,
              postgresql_where=text("is_default"), sqlite_where=text("is_default")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    plan_type: Mapped[str] = mapped_column(String(20), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    notes: Mapped[Optional[str]] = mapped_column(Text)


class Service(Base, TimestampMixin):
    __tablename__ = "services"
    __table_args__ = (
        CheckConstraint(_in("category", SERVICE_CATEGORIES), name="ck_services_category"),
        CheckConstraint("gst_rate >= 0 AND gst_rate <= 100", name="ck_services_gst_rate"),
        CheckConstraint("doctor_id IS NULL OR category = 'consultation'", name="ck_services_doctor_category"),
        CheckConstraint("lab_test_id IS NULL OR category = 'lab'", name="ck_services_lab_category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    sac_hsn: Mapped[Optional[str]] = mapped_column(String(10))
    gst_rate: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False, default=Decimal("0"),
                                              server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    doctor_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("doctors.id"), unique=True)
    lab_test_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("lab_test_master.id"), unique=True)
    package_valid_days: Mapped[Optional[int]] = mapped_column(Integer)      # A-31: packages only; NULL = 30
    package_doctor_amount: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2))    # A-32: per consultation in the package; NULL = 0
    package_doctor_less: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2))       # instead: the doctor's usual fee less this percentage


class ServicePrice(Base, TimestampMixin):
    __tablename__ = "service_prices"
    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_service_prices_price"),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="ck_service_prices_period"),
        Index("ix_service_prices_lookup", "service_id", "rate_plan_id", "facility_id", "effective_from"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id"), nullable=False)
    rate_plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rate_plans.id"), nullable=False, index=True)
    facility_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("facilities.id"))
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[Optional[date]] = mapped_column(Date)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column()
