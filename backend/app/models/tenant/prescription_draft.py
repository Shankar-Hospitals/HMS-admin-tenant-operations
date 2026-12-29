"""HMS-R024: what a doctor typed on the prescription page and has not saved yet.

It is the page's form as it stood, also half filled in. It is not a prescription: nothing here is ordered, checked,
printed or shown to the pharmacy. Saving the prescription removes it.
"""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import DateTime, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PrescriptionDraft(Base):
    __tablename__ = "prescription_drafts"

    visit_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("visits.id", ondelete="CASCADE"), primary_key=True)
    form: Mapped[dict] = mapped_column(JSONB, nullable=False)
    saved_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column()
    saved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
