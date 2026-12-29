from typing import Optional

from pydantic import BaseModel


class PatientIdentity(BaseModel):
    """HMS-R034: what tells two patients with the same name apart. On every staff worklist item and work page."""
    uhid: Optional[str] = None
    patient_age: Optional[str] = None      # "34 y", "7 m" or "12 d" on the hospital's day
    patient_gender: Optional[str] = None
