"""A-33 (HMS-R053): the file for Tally."""
from datetime import date, datetime
from typing import Annotated, Dict, List, Optional

from pydantic import BaseModel, StringConstraints

TallyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class TallyNames(BaseModel):
    """As they are in Tally. The keys are fixed: every one of them needs a name."""
    ledgers: Dict[str, TallyName]
    voucher_types: Dict[str, TallyName]


class TallyOverview(BaseModel):
    last_day: Optional[date] = None
    last_made_at: Optional[datetime] = None
    yesterday: date
    changed: List[date]         # handed over, and different since


class TallyFileIn(BaseModel):
    first: date
    last: date
