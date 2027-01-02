"""A-33 (HMS-R053): the books of a day as a file for Tally (billing officers and the administrator)."""
from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_role
from app.db.engine import get_session
from app.schemas.tally import TallyFileIn, TallyNames, TallyOverview
from app.services import tally as svc

router = APIRouter()
require_finance = require_role("billing_officer", "hospital_admin")


@router.get("", response_model=TallyOverview)
async def tally_overview(session: AsyncSession = Depends(get_session), _: dict = Depends(require_finance)):
    return await svc.overview(session)


@router.get("/names", response_model=TallyNames)
async def tally_names(session: AsyncSession = Depends(get_session), _: dict = Depends(require_finance)):
    return await svc.names(session)


@router.put("/names", response_model=TallyNames)
async def save_tally_names(payload: TallyNames, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_finance)):
    await svc.save_names(session, payload.model_dump(), current_user)
    await session.commit()
    return await svc.names(session)


@router.post("/file", response_class=Response, responses={200: {"content": {"application/xml": {}}}})
async def tally_file(payload: TallyFileIn, session: AsyncSession = Depends(get_session), current_user: dict = Depends(require_finance)):
    """The XML file of these days, which are over, and of earlier ones that changed since they were handed over."""
    content = await svc.make(session, payload.first, payload.last, current_user)
    await session.commit()
    return Response(content, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="tally-{payload.first}-to-{payload.last}.xml"', "Cache-Control": "no-store"})
