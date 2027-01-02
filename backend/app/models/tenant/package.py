"""A-31 (HMS-R053): health check-up packages. Sold as one service at one price; every part is kept track of.

* ``PackagePart``: what a package consists of, as the hospital sells it today. A lab test, a procedure, a consultation with
  one doctor (``service_id``), or a consultation with any doctor of a department (``department_id``).
* ``PatientPackage`` and ``PatientPackagePart``: one sale, with the parts as they were that day. Lab tests are on a lab order
  (``lab_orders.patient_package_id``), procedures on a procedure order, and a consultation names the visit that used it.
  Whether the sale is paid or taken back is read from its bill (``app.services.packages``).
"""
import uuid
from datetime import date
from decimal import Decimal
from typing import Optional

from sqlalchemy import CheckConstraint, Date, ForeignKey, Integer, Numeric, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class PackagePart(Base, TimestampMixin):
    __tablename__ = "package_parts"
    __table_args__ = (
        CheckConstraint("(service_id IS NULL) <> (department_id IS NULL)", name="ck_package_parts_what"),
        CheckConstraint("qty BETWEEN 1 AND 20", name="ck_package_parts_qty"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    package_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    service_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("services.id"))
    department_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("departments.id"))
    qty: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class PatientPackage(Base, TimestampMixin):
    __tablename__ = "patient_packages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patients.id"), nullable=False, index=True)
    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id"), nullable=False, index=True)
    service_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("services.id"), nullable=False)
    invoice_line_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoice_lines.id"), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    valid_until: Mapped[date] = mapped_column(Date, nullable=False)      # the last day to start a consultation
    doctor_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False, default=Decimal("0"), server_default=text("0"))   # A-32
    doctor_less: Mapped[Optional[Decimal]] = mapped_column(Numeric(5, 2))      # instead: the doctor's usual fee less this percentage
    sold_by: Mapped[uuid.UUID] = mapped_column(nullable=False)


class PatientPackagePart(Base, TimestampMixin):
    __tablename__ = "patient_package_parts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    patient_package_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("patient_packages.id"), nullable=False, index=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)        # lab | procedure | consultation
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    service_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("services.id"))
    department_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("departments.id"))
    lab_order_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("lab_orders.id"))
    procedure_order_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("procedure_orders.id"))
    visit_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("visits.id"), index=True)   # free again if it is cancelled


__all__ = ["PackagePart", "PatientPackage", "PatientPackagePart"]
