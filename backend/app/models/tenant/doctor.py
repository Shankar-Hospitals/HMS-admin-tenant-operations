from typing import Optional
import uuid

from sqlalchemy import Boolean, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class Doctor(Base, TimestampMixin):
    __tablename__ = "doctors"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(nullable=False)  # references public.users.id
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    specialization: Mapped[str] = mapped_column(String(255), nullable=False)
    department_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("departments.id"))
    consultation_fee: Mapped[float] = mapped_column(Numeric(10, 2), default=0.0, nullable=False)
    qualification: Mapped[Optional[str]] = mapped_column(String(500))
    experience_years: Mapped[Optional[int]] = mapped_column()
    # A-46: medical council registration, printed on prescriptions and the Schedule H register
    registration_number: Mapped[Optional[str]] = mapped_column(String(50))
    registration_council: Mapped[Optional[str]] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # A-17: a revisit within ``free_follow_up_days`` of a paid consultation is free, up to
    # ``free_follow_up_visits`` times per paid visit. 0 days turns free follow-ups off for this doctor.
    free_follow_up_days: Mapped[int] = mapped_column(Integer, default=7, server_default="7", nullable=False)
    free_follow_up_visits: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    # HMS-R035: "classic" or "notes_first"; each doctor chooses during the trial of the new screen
    consultation_layout: Mapped[str] = mapped_column(String(20), default="classic", server_default="classic", nullable=False)
