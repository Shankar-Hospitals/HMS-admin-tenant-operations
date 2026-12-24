import uuid
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

PictureStatus = Literal["PENDING", "APPROVED", "RETIRED"]


class PatientPictureRead(BaseModel):
    id: uuid.UUID
    title: str
    icd10_codes: List[str]
    source: str
    licence: str
    credit: Optional[str] = None
    status: PictureStatus
    approved_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class PictureSuggestionRequest(BaseModel):
    notes: str = Field(min_length=1, max_length=20_000)


class PictureSuggestionRead(BaseModel):
    id: uuid.UUID
    status: Literal["pending", "done", "failed"]
    pictures: List[PatientPictureRead] = []
