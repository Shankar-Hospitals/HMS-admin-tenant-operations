"""A-52: patient merge."""
import uuid
from datetime import datetime
from typing import Dict, Optional

from pydantic import BaseModel, Field


class PatientMergeCreate(BaseModel):
    source_patient_id: uuid.UUID   # the duplicate: becomes inactive, its UHID points to the kept record
    target_patient_id: uuid.UUID   # the record kept
    reason: str = Field(min_length=3, max_length=1000)


class PatientMergeUndo(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class PatientMergePreview(BaseModel):
    source_patient_id: uuid.UUID
    source_uhid: str
    target_patient_id: uuid.UUID
    target_uhid: str
    counts: Dict[str, int]


class PatientMergeRead(BaseModel):
    id: uuid.UUID
    source_patient_id: uuid.UUID
    target_patient_id: uuid.UUID
    source_uhid: str
    target_uhid: str
    reason: str
    status: str
    merged_at: datetime
    undone_at: Optional[datetime] = None
    undo_reason: Optional[str] = None
    counts: Dict[str, int] = {}

    model_config = {"from_attributes": True}


def merge_read(record) -> dict:
    data = PatientMergeRead.model_validate(record).model_dump()
    data["counts"] = {k: len(v) for k, v in (record.moved or {}).items()}
    return data


__all__ = ["PatientMergeCreate", "PatientMergePreview", "PatientMergeRead", "PatientMergeUndo", "merge_read"]
