from typing import Optional
import uuid

from sqlalchemy import Boolean, CheckConstraint, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Department(Base, TimestampMixin):
    __tablename__ = "departments"
    __table_args__ = (CheckConstraint("payment_rule IN ('off', 'warn', 'block')", name="ck_departments_payment_rule"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(String(500))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # HMS-R043: must the bill be paid before the doctor calls the patient in? off | warn | block (services/payment_gate)
    payment_rule: Mapped[str] = mapped_column(String(10), nullable=False, default="warn", server_default="warn")
