"""HMS-R029: ``/setup-checklist``, what a hospital still has to enter before it can start."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.services import setup_checklist
from app.services.audit_service import record_audit
from app.services.icd10_standard import load_standard_icd10

router = APIRouter()
_admin = require_role("hospital_admin")


class SetupItemRead(BaseModel):
    key: str
    state: str   # ready | missing | not_used (the feature is switched off for this hospital)
    detail: str


class SetupChecklistRead(BaseModel):
    ready: bool
    items: list[SetupItemRead]


class Icd10LoadRead(BaseModel):
    added: int


@router.get("", response_model=SetupChecklistRead)
async def read_checklist(session: AsyncSession = Depends(get_session), current_user: dict = Depends(_admin)):
    items = await setup_checklist.checklist(session, current_user["tenant_schema"])
    return {"ready": all(i["state"] != "missing" for i in items), "items": items}


@router.post("/icd10", response_model=Icd10LoadRead)
async def load_icd10(session: AsyncSession = Depends(get_session), current_user: dict = Depends(_admin)):
    """Add the standard diagnosis list. Codes the hospital already has are left as they are."""
    added = await load_standard_icd10(session, current_user["tenant_schema"])
    record_audit(session, current_user=current_user, action="IMPORT", resource_type="icd10_codes",
                 resource_id=None, new_value={"added": added})
    await session.commit()
    return {"added": added}
