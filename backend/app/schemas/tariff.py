"""A-13: tariff master request/response schemas. Money is Decimal."""
import uuid
from datetime import date
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, Field

PlanType = Literal["general", "corporate", "staff", "senior", "insurance", "other"]
ServiceCategory = Literal["consultation", "lab", "procedure", "package", "pharmacy"]


class RatePlanCreate(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=200)
    plan_type: PlanType
    notes: Optional[str] = Field(None, max_length=2000)


class RatePlanUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    notes: Optional[str] = Field(None, max_length=2000)
    is_active: Optional[bool] = None


class RatePlanRead(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    plan_type: str
    is_default: bool
    is_active: bool
    notes: Optional[str] = None

    model_config = {"from_attributes": True}


class ServiceCreate(BaseModel):
    code: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=200)
    # consultation services for a doctor and lab services for a lab test are created from those masters
    category: ServiceCategory
    sac_hsn: Optional[str] = Field(None, max_length=10)
    gst_rate: Decimal = Field(Decimal("0"), ge=0, le=100, max_digits=5, decimal_places=2)


class ServiceUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=200)
    sac_hsn: Optional[str] = Field(None, max_length=10)
    gst_rate: Optional[Decimal] = Field(None, ge=0, le=100, max_digits=5, decimal_places=2)
    is_active: Optional[bool] = None


class ServiceRead(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    category: str
    sac_hsn: Optional[str] = None
    gst_rate: Decimal
    is_active: bool
    doctor_id: Optional[uuid.UUID] = None
    lab_test_id: Optional[uuid.UUID] = None
    price: Optional[Decimal] = None     # HMS-R043: today's general price, in the list only

    model_config = {"from_attributes": True}


class ServicePriceCreate(BaseModel):
    rate_plan_id: uuid.UUID
    facility_id: Optional[uuid.UUID] = None  # NULL = all facilities
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    effective_from: date
    effective_to: Optional[date] = None


class ServicePriceChange(BaseModel):
    """HMS-R043: a new price from a day on. The price in force ends the day before."""
    rate_plan_id: Optional[uuid.UUID] = None    # None = the default plan
    facility_id: Optional[uuid.UUID] = None     # None = all facilities
    price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)
    effective_from: date


class CatalogueItem(BaseModel):
    """A service as the bill page offers it for one visit."""
    id: uuid.UUID
    code: str
    name: str
    category: str
    gst_rate: Decimal
    doctor_id: Optional[uuid.UUID] = None
    price: Optional[Decimal] = None     # None: no price today


class Catalogue(BaseModel):
    rate_plan_id: Optional[uuid.UUID] = None
    may_type_charges: bool
    items: list[CatalogueItem]


class BillingRules(BaseModel):
    typed_charges: Optional[Literal["billing", "counter"]] = None       # left out in a PUT: unchanged
    online_refunds: Optional[Literal["manual", "automatic"]] = None     # HMS-R044
    lab_payment: Optional[Literal["first", "later"]] = None             # HMS-R070


class VisitRatePlan(BaseModel):
    rate_plan_id: uuid.UUID


class ServicePriceEnd(BaseModel):
    effective_to: date


class ServicePriceRead(BaseModel):
    id: uuid.UUID
    service_id: uuid.UUID
    rate_plan_id: uuid.UUID
    facility_id: Optional[uuid.UUID] = None
    price: Decimal
    effective_from: date
    effective_to: Optional[date] = None

    model_config = {"from_attributes": True}


class PriceQuoteRead(BaseModel):
    service_id: uuid.UUID
    rate_plan_id: uuid.UUID
    facility_id: Optional[uuid.UUID] = None
    service_price_id: uuid.UUID
    price: Decimal
    effective_from: date
    effective_to: Optional[date] = None
    fell_back_to_general: bool
