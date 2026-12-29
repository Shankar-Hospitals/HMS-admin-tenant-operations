from typing import Optional
import uuid
from datetime import date, datetime

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, Sequence, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


# A-21: per-hospital UHID numbers (created by migration 0114; declared here so metadata.create_all makes it too).
UHID_SEQUENCE = Sequence("uhid_seq", start=1, metadata=Base.metadata)


class Patient(Base, TimestampMixin):
    __tablename__ = "patients"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    uhid: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)  # "" for a patient with one name (HMS-R036)
    dob: Mapped[Optional[date]] = mapped_column(Date)
    dob_estimated: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"), nullable=False)  # HMS-R036: from an age
    age: Mapped[Optional[int]] = mapped_column(Integer)
    gender: Mapped[str] = mapped_column(String(10), nullable=False)  # male | female | other
    phone: Mapped[str] = mapped_column(String(15), nullable=False, index=True)
    email: Mapped[Optional[str]] = mapped_column(String(255))
    address: Mapped[Optional[str]] = mapped_column(Text)
    blood_group: Mapped[Optional[str]] = mapped_column(String(5))
    insurance_provider: Mapped[Optional[str]] = mapped_column(String(255))
    insurance_id: Mapped[Optional[str]] = mapped_column(String(100))
    # A-21: Aadhaar is never stored in clear. Ciphertext (AES-256-GCM under the integration master key), a keyed
    # hash for exact matching, and the last four digits for display and search. See app.core.pii_crypto.
    aadhaar_encrypted: Mapped[Optional[str]] = mapped_column(Text)
    aadhaar_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    aadhaar_last4: Mapped[Optional[str]] = mapped_column(String(4), index=True)
    # A-21: the number from the previous system (e.g. MocDoc), kept for search.
    legacy_uhid: Mapped[Optional[str]] = mapped_column(String(30), index=True)
    emergency_contact_name: Mapped[Optional[str]] = mapped_column(String(200))
    emergency_contact_phone: Mapped[Optional[str]] = mapped_column(String(15))
    emergency_contact_relation: Mapped[Optional[str]] = mapped_column(String(50))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # A-13: tariff plan used to price this patient's services (NULL = the general/default plan).
    rate_plan_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("rate_plans.id"), index=True)
    # A-51: language for printed instructions (ISO 639-1, e.g. "kn"); NULL = English.
    preferred_language: Mapped[Optional[str]] = mapped_column(String(10))
    # A-52: a merged duplicate points to the patient kept; its UHID still finds that patient
    merged_into_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("patients.id"), index=True)
    merged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    @property
    def aadhaar_masked(self) -> Optional[str]:
        return f"XXXX XXXX {self.aadhaar_last4}" if self.aadhaar_last4 else None
