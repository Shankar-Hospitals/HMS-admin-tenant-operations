"""A-48: privacy notice and consent schemas."""
import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class PrivacyNoticeCreate(BaseModel):
    text_en: str = Field(..., min_length=20, max_length=20000)
    local_language: Optional[str] = Field(None, pattern=r"^[a-z]{2,3}$")   # ISO 639 code, e.g. "kn"
    text_local: Optional[str] = Field(None, max_length=40000)


class PrivacyNoticeRead(BaseModel):
    id: uuid.UUID
    version: int
    text_en: str
    local_language: Optional[str] = None
    text_local: Optional[str] = None
    published_at: datetime

    model_config = {"from_attributes": True}


class ConsentPurposes(BaseModel):
    treatment: bool
    messaging: bool
    research: bool


class ConsentCapture(BaseModel):
    """The patient's answers to the notice version shown to them."""
    notice_version: int = Field(..., ge=1)
    purposes: ConsentPurposes


class PublicConsentCapture(ConsentCapture):
    patient_id: uuid.UUID


class ConsentWithdraw(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


class PurposeStatus(BaseModel):
    granted: bool
    active: bool
    notice_version: int
    channel: str
    given_at: datetime
    withdrawn_at: Optional[datetime] = None
    withdraw_reason: Optional[str] = None


class ConsentStatusRead(BaseModel):
    current_notice_version: Optional[int] = None
    needs_consent: bool
    purposes: dict[str, Optional[PurposeStatus]]
