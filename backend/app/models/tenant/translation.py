"""A-51: hospital-maintained display strings in a second language (no machine translation)."""
import uuid
from typing import Optional

from sqlalchemy import CheckConstraint, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

TRANSLATION_KINDS = ("medicine", "frequency", "timing", "route", "label")


class DisplayTranslation(Base, TimestampMixin):
    __tablename__ = "display_translations"
    __table_args__ = (
        CheckConstraint("kind IN ('medicine', 'frequency', 'timing', 'route', 'label')",
                        name="ck_display_translations_kind"),
        UniqueConstraint("language", "kind", "source_key", name="uq_display_translations_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    language: Mapped[str] = mapped_column(String(10), nullable=False)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    # normalised (trimmed, lower case) English text or code: "bd", "after food", "oral", "paracetamol 650"
    source_key: Mapped[str] = mapped_column(String(200), nullable=False)
    text: Mapped[str] = mapped_column(String(500), nullable=False)
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(nullable=True)
