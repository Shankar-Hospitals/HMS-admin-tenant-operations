"""HMS-R016: lab report files, stored inside the hospital and opened with the staff login.

The type is read from the content, not from the name the browser sends. A file is stored once under its checksum,
and replacing a report keeps the earlier one. After verification the report is fixed.
"""
from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tenant.lab_order import LabOrder, LabResult
from app.models.tenant.lab_report_file import LabReportFile
from app.services import certificates
from app.services.document_storage import LocalFileDocumentStorage

MAX_BYTES = 10 * 1024 * 1024
storage = LocalFileDocumentStorage("lab-reports")


def report_path(order_id: uuid.UUID) -> str:
    """What ``report_url`` holds: where staff open the report. It needs their login."""
    return f"/api/v1/lab/{order_id}/results/report"


def _check(data: bytes) -> tuple[str, str]:
    if not data:
        raise HTTPException(status_code=422, detail="The file is empty")
    if len(data) > MAX_BYTES:
        raise HTTPException(status_code=413, detail="The file is larger than 10 MB")
    try:
        content_type, ext = certificates.sniff(data)
        if content_type != "application/pdf":
            certificates.verify_image(data)
    except certificates.SignedFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return content_type, ext


async def current(session: AsyncSession, order_id: uuid.UUID) -> LabReportFile | None:
    return await session.scalar(select(LabReportFile).where(
        LabReportFile.lab_order_id == order_id, LabReportFile.replaced_at.is_(None)))


async def attach(session: AsyncSession, order: LabOrder, result: LabResult, data: bytes, *,
                 by: uuid.UUID) -> tuple[LabReportFile, LabReportFile | None]:
    """Store the file as the (locked) order's report. Returns it and the one it replaced."""
    if order.status != "result_ready":
        raise HTTPException(status_code=409, detail="A report can be added or replaced only before the results are verified")
    content_type, ext = await asyncio.to_thread(_check, data)
    digest = hashlib.sha256(data).hexdigest()
    old = await current(session, order.id)
    if old is not None and old.sha256 == digest:
        return old, None                                   # the same file sent again
    key = f"{order.id}/{digest}.{ext}"
    try:
        await asyncio.to_thread(storage.write, key, data)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="The file could not be stored. Try again.") from exc
    if old is not None:
        old.replaced_at = datetime.now(timezone.utc)
        await session.flush()                              # one current file per order
    row = LabReportFile(id=uuid.uuid4(), lab_order_id=order.id, file_key=key, content_type=content_type,
                        size_bytes=len(data), sha256=digest, uploaded_by_user_id=by)
    session.add(row)
    result.report_url = report_path(order.id)
    return row, old


async def respond(session: AsyncSession, order_id: uuid.UUID) -> Response:
    """The file itself, for a caller already checked to see this order."""
    row = await current(session, order_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No report available for this order")

    def read() -> bytes:
        data = storage.read(row.file_key)
        if hashlib.sha256(data).hexdigest() != row.sha256:
            raise OSError("Stored lab report does not match its checksum")
        return data
    try:
        data = await asyncio.to_thread(read)
    except OSError as exc:
        raise HTTPException(status_code=503, detail="The report file could not be read") from exc
    return Response(content=data, media_type=row.content_type,
                    headers={"Content-Disposition": f'inline; filename="lab-report-{row.id}"', "Cache-Control": "no-store",
                             "X-Content-Type-Options": "nosniff"})
