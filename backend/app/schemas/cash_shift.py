import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ShiftOpen(BaseModel):
    opening_float: Decimal = Field(default=Decimal("0"), ge=0)


class ShiftClose(BaseModel):
    counted: Dict[str, Decimal] = Field(default_factory=dict, description="Counted amount per payment mode")
    remarks: Optional[str] = Field(default=None, max_length=2000)


class ShiftReopen(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class CashierShiftRead(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    user_role: str
    facility_id: Optional[uuid.UUID] = None
    status: str
    opened_at: datetime
    opening_float: Decimal
    closed_at: Optional[datetime] = None
    closed_by: Optional[uuid.UUID] = None
    counted: Optional[Dict[str, str]] = None
    system_totals: Optional[Dict[str, str]] = None
    variance: Optional[Dict[str, str]] = None
    total_counted: Optional[Decimal] = None
    total_system: Optional[Decimal] = None
    total_variance: Optional[Decimal] = None
    remarks: Optional[str] = None
    reopened_at: Optional[datetime] = None
    reopened_by: Optional[uuid.UUID] = None
    reopen_reason: Optional[str] = None
    close_history: Optional[List[Dict[str, Any]]] = None
    collections: Dict[str, str] = {}
    collected_total: Decimal = Decimal("0")
    refunds: Dict[str, str] = {}  # A-50: refunds handed back during the shift, per mode
    refunded_total: Decimal = Decimal("0")

    model_config = {"from_attributes": True}


class DayEndShift(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    user_role: str
    status: str
    opened_at: datetime
    closed_at: Optional[datetime] = None
    opening_float: Decimal
    collections: Dict[str, str]
    collected_total: Decimal
    refunds: Dict[str, str] = {}
    refunded_total: Decimal = Decimal("0")
    counted: Optional[Dict[str, str]] = None
    system_totals: Optional[Dict[str, str]] = None
    variance: Optional[Dict[str, str]] = None
    total_variance: Optional[Decimal] = None
    remarks: Optional[str] = None


class DayEndAccount(BaseModel):
    """Money of one payment account: hospital, pharmacy or lab. ``*_online`` is the part Razorpay settles."""
    account: str
    collected: Decimal
    collected_online: Decimal
    refunded: Decimal
    refunded_online: Decimal
    net: Decimal


class DayEndReport(BaseModel):
    facility_id: Optional[uuid.UUID] = None
    date: date
    shifts: List[DayEndShift]
    open_shifts: int
    collections_by_mode: Dict[str, str]
    collections_by_user: Dict[str, Dict[str, str]]
    collections_total: Decimal
    refunds_by_mode: Dict[str, str] = {}
    refunds_total: Decimal = Decimal("0")
    net_total: Decimal = Decimal("0")
    total_variance: Decimal
    not_in_shift_by_mode: Dict[str, str]
    not_in_shift_total: Decimal
    accounts: List[DayEndAccount] = []      # HMS-R044
    dues_total: Decimal = Decimal("0")      # HMS-R009: still to collect on the bills made that day
    dues_count: int = 0
