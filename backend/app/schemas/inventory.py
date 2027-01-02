import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Optional

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator


class PharmacyLocationCreate(BaseModel):
    location_code: str = Field(min_length=1, max_length=50)
    location_name: str = Field(min_length=1, max_length=200)

    @field_validator("location_code", "location_name")
    @classmethod
    def normalize_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value cannot be blank")
        return value


class PharmacyLocationRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    facility_id: uuid.UUID
    location_code: str
    location_name: str
    location_type: str
    active: bool

    model_config = {"from_attributes": True}


class InventoryBatchRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    facility_id: uuid.UUID
    pharmacy_location_id: uuid.UUID
    medicine_id: uuid.UUID
    batch_number: str
    manufacturing_date: Optional[date] = None
    expiry_date: Optional[date] = None
    purchase_rate: Decimal
    mrp: Optional[Decimal] = None
    received_quantity: Decimal
    available_quantity: Decimal
    reserved_quantity: Decimal
    supplier_id: Optional[uuid.UUID] = None
    goods_receipt_id: Optional[uuid.UUID] = None
    goods_receipt_item_id: Optional[uuid.UUID] = None
    status: str
    created_at: datetime
    updated_at: datetime
    # HMS-R056: for the stock screens
    medicine_name: Optional[str] = None
    is_being_counted: bool = False
    ledger_difference: Optional[Decimal] = Field(None, description="Balance minus what its movements add up to; 0 is right")

    model_config = {"from_attributes": True}


class StockTransactionRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    facility_id: uuid.UUID
    pharmacy_location_id: uuid.UUID
    medicine_id: uuid.UUID
    inventory_batch_id: Optional[uuid.UUID] = None
    transaction_type: str
    quantity: Decimal
    previous_balance: Decimal
    new_balance: Decimal
    reference_type: str
    reference_id: uuid.UUID
    reason: Optional[str] = None
    performed_by: Optional[uuid.UUID] = None
    created_at: datetime
    # HMS-R056: for the stock screens
    medicine_name: Optional[str] = None
    batch_number: Optional[str] = None
    performed_by_name: Optional[str] = None
    approved_by_name: Optional[str] = Field(None, description="Who approved a stock adjustment")

    model_config = {"from_attributes": True}


class InventoryBalanceRead(BaseModel):
    tenant_id: Optional[str] = None
    facility_id: Optional[str] = None
    pharmacy_location_id: str
    medicine_id: str
    on_hand: Decimal
    reserved: Decimal
    available: Decimal


class InventoryReconciliationRead(BaseModel):
    inventory_batch_id: str
    cached_balance: Decimal
    ledger_balance: Decimal
    difference: Decimal
    is_consistent: bool


class StockAdjustmentCreate(BaseModel):
    """HMS-R056: asks for a correction. Stock changes when another person approves it."""
    inventory_batch_id: uuid.UUID
    quantity: Decimal = Field(max_digits=12, decimal_places=3, description="Above 0 adds stock, below 0 takes it out")
    reference_id: uuid.UUID = Field(description="Made by the client; sending the same one again asks once")
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=255)]


class StockAdjustmentDecision(BaseModel):
    approve: bool
    note: Optional[Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]] = None

    @model_validator(mode="after")
    def _say_why_not(self):
        if not self.approve and not self.note:
            raise ValueError("Say why it is refused")
        return self


class StockAdjustmentRead(BaseModel):
    id: uuid.UUID
    pharmacy_location_id: uuid.UUID
    medicine_id: uuid.UUID
    inventory_batch_id: uuid.UUID
    quantity: Decimal
    balance_when_asked: Decimal
    reason: str
    status: str
    requested_by: uuid.UUID
    requested_at: datetime
    decided_by: Optional[uuid.UUID] = None
    decided_at: Optional[datetime] = None
    decision_note: Optional[str] = None
    stock_transaction_id: Optional[uuid.UUID] = None
    medicine_name: Optional[str] = None
    batch_number: Optional[str] = None
    requested_by_name: Optional[str] = None
    decided_by_name: Optional[str] = None
