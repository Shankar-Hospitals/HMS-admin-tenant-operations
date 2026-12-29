"""Medical certificates, procedure consent forms and their hospital templates (A-27).

Only doctors issue certificates and create consent forms, for visits assigned to them. Nurses and reception can
record the signature (on screen or a scanned paper form) and everyone on the care team can list and print them.
Nothing is deleted: cancelling keeps the record with a reason and the PDF shows it as cancelled.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import roles as user_roles
from app.core.dependencies import require_role
from app.db.engine import get_session
from app.models.tenant.certificate import CertificateTemplate, ConsentForm, MedicalCertificate
from app.models.tenant.document import DOCUMENT_TYPE_CONSENT_FORM, DOCUMENT_TYPE_MEDICAL_CERTIFICATE
from app.models.tenant.doctor import Doctor
from app.models.tenant.patient import Patient
from app.models.tenant.visit import Visit, VisitStatus
from app.schemas.certificate import (
    CancelRequest, CertificateCreate, CertificateRead, CertificateTemplateCreate, CertificateTemplateRead,
    CertificateTemplateUpdate, ConsentFormCreate, ConsentFormRead, ConsentSignature, PatientCertificates,
)
from app.services import certificates as svc
from app.services.appointment_status import actor_id
from app.services.audit_service import record_audit
from app.services.document_service import (
    DocumentFinalizationError, DocumentIntegrityError, finalize_document, read_document_bytes,
)
from app.services.document_storage import DocumentStorageConflict, DocumentStorageError
from app.services.notifications import hospital_context
from app.services.prescription_document import prescription_document_storage
from app.services.tariff import tenant_today

templates_router = APIRouter()
certificates_router = APIRouter()
consent_router = APIRouter()

READ_ROLES = ("doctor", "nurse", "receptionist", "hospital_admin")
SIGN_ROLES = ("doctor", "nurse", "receptionist")


# ── helpers ───────────────────────────────────────────────────────────────────

async def _my_doctor(session: AsyncSession, current_user: dict) -> Doctor | None:
    if current_user.get("role") != "doctor":
        return None
    doctor = await session.scalar(select(Doctor).where(Doctor.user_id == actor_id(current_user)))
    if doctor is None:
        raise HTTPException(status_code=403, detail="No doctor profile for this user")
    return doctor


async def _doctor_visit(session: AsyncSession, visit_id: uuid.UUID, current_user: dict) -> tuple[Visit, Doctor]:
    visit = await session.get(Visit, visit_id)
    if visit is None:
        raise HTTPException(status_code=404, detail="Visit not found")
    if visit.status == VisitStatus.CANCELLED.value:
        raise HTTPException(status_code=409, detail="The visit is cancelled")
    me = await _my_doctor(session, current_user)
    if me is None or me.id != visit.doctor_id:
        raise HTTPException(status_code=403, detail="This visit is not assigned to your doctor")
    return visit, me


async def _template(session: AsyncSession, template_id: Optional[uuid.UUID], kind: str) -> CertificateTemplate | None:
    if template_id is None:
        return None
    template = await session.get(CertificateTemplate, template_id)
    if template is None or not template.is_active or template.kind != kind:
        raise HTTPException(status_code=422, detail="Pick an active template of this kind")
    return template


async def _names(session: AsyncSession, row) -> dict:
    patient = await session.get(Patient, row.patient_id)
    doctor = await session.get(Doctor, row.doctor_id)
    return {"patient_name": f"{patient.first_name} {patient.last_name or ''}".strip() if patient else None,
            "doctor_name": doctor.full_name if doctor else None}


async def _certificate_out(session: AsyncSession, cert: MedicalCertificate) -> dict:
    return {**CertificateRead.model_validate(cert).model_dump(), **await _names(session, cert)}


async def _consent_out(session: AsyncSession, form: ConsentForm) -> dict:
    return {**ConsentFormRead.model_validate(form).model_dump(), **await _names(session, form)}


async def _can_cancel(session: AsyncSession, current_user: dict, doctor_id: uuid.UUID) -> None:
    me = await _my_doctor(session, current_user)
    if me is not None and me.id != doctor_id:
        raise HTTPException(status_code=403, detail="Only the issuing doctor or a hospital admin can cancel this")


async def _pdf(session: AsyncSession, current_user: dict, *, document_type: str, parent_id: uuid.UUID,
               snapshot: dict, render, filename: str) -> Response:
    try:
        document = await finalize_document(
            session, document_type=document_type, parent_id=parent_id, snapshot=snapshot, render_pdf=render,
            storage=prescription_document_storage, generated_by_user_id=actor_id(current_user))
        await session.commit()
        pdf = await asyncio.to_thread(read_document_bytes, prescription_document_storage, document)
    except (DocumentFinalizationError, DocumentIntegrityError, OSError) as exc:
        raise HTTPException(status_code=503, detail="The PDF could not be generated; try again") from exc
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'})


# ── templates (hospital-controlled wording) ───────────────────────────────────

@templates_router.get("", response_model=List[CertificateTemplateRead])
async def list_templates(kind: Optional[str] = None, include_inactive: bool = False,
                         session: AsyncSession = Depends(get_session),
                         current_user: dict = Depends(require_role("doctor", "hospital_admin"))):
    stmt = select(CertificateTemplate)
    if kind:
        stmt = stmt.where(CertificateTemplate.kind == kind)
    if not (include_inactive and user_roles.acts_as(current_user, "hospital_admin")):
        stmt = stmt.where(CertificateTemplate.is_active.is_(True))
    return (await session.scalars(stmt.order_by(CertificateTemplate.kind, CertificateTemplate.name))).all()


@templates_router.get("/placeholders")
async def template_placeholders(current_user: dict = Depends(require_role("doctor", "hospital_admin"))):
    """The placeholders each kind may use, and the built-in wording used when no template is picked."""
    return {kind: {"placeholders": sorted(svc.allowed_fields(kind)), "default_body": body}
            for kind, body in svc.DEFAULT_BODIES.items()}


@templates_router.post("", response_model=CertificateTemplateRead, status_code=status.HTTP_201_CREATED)
async def create_template(payload: CertificateTemplateCreate, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role("hospital_admin"))):
    try:
        svc.validate_template(payload.kind, payload.body)
    except svc.TemplateError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    template = CertificateTemplate(id=uuid.uuid4(), kind=payload.kind, name=payload.name.strip(), body=payload.body,
                                   is_active=True, created_by=actor_id(current_user))
    session.add(template)
    record_audit(session, current_user=current_user, action="CREATE", resource_type="certificate_template",
                 resource_id=template.id, new_value={"kind": template.kind, "name": template.name})
    await session.commit()
    await session.refresh(template)
    return template


@templates_router.patch("/{template_id}", response_model=CertificateTemplateRead)
async def update_template(template_id: uuid.UUID, payload: CertificateTemplateUpdate,
                          session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role("hospital_admin"))):
    template = await session.get(CertificateTemplate, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("body") is not None:
        try:
            svc.validate_template(template.kind, changes["body"])
        except svc.TemplateError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    old = {"name": template.name, "body": template.body, "is_active": template.is_active}
    for key, value in changes.items():
        if value is not None:
            setattr(template, key, value.strip() if key == "name" else value)
    record_audit(session, current_user=current_user, action="UPDATE", resource_type="certificate_template",
                 resource_id=template.id, old_value=old,
                 new_value={"name": template.name, "body": template.body, "is_active": template.is_active})
    await session.commit()
    await session.refresh(template)
    return template


# ── certificates ──────────────────────────────────────────────────────────────

@certificates_router.post("", response_model=CertificateRead, status_code=status.HTTP_201_CREATED)
async def issue_certificate(payload: CertificateCreate, session: AsyncSession = Depends(get_session),
                            current_user: dict = Depends(require_role("doctor"))):
    visit, doctor = await _doctor_visit(session, payload.visit_id, current_user)
    template = await _template(session, payload.template_id, payload.kind)
    patient = await session.get(Patient, visit.patient_id)
    today = await tenant_today(session)
    days = svc.leave_days(payload.from_date, payload.to_date) if payload.kind == "sick_leave" else None
    values = {**svc.patient_fields(patient, today), "date": svc.fmt_date(today),
              "from_date": svc.fmt_date(payload.from_date), "to_date": svc.fmt_date(payload.to_date),
              "days": f"{days} day{'s' if days != 1 else ''}" if days else "", "doctor_name": doctor.full_name,
              "diagnosis": (payload.diagnosis or "").strip()}
    cert = MedicalCertificate(
        id=uuid.uuid4(), certificate_number=await svc.next_certificate_number(session), visit_id=visit.id,
        patient_id=visit.patient_id, doctor_id=doctor.id, template_id=template.id if template else None,
        kind=payload.kind, from_date=payload.from_date, to_date=payload.to_date, days=days,
        diagnosis=(payload.diagnosis or "").strip() or None,
        addressed_to=(payload.addressed_to or "").strip() or None,
        body=svc.render_body(payload.kind, template.body if template else None, values),
        remarks=(payload.remarks or "").strip() or None, status="ISSUED", issued_on=today,
        issued_by=actor_id(current_user))
    session.add(cert)
    record_audit(session, current_user=current_user, action="ISSUE", resource_type="medical_certificate",
                 resource_id=cert.id, patient_id=visit.patient_id, visit_id=visit.id,
                 new_value={"number": cert.certificate_number, "kind": cert.kind,
                            "from_date": str(cert.from_date or ""), "to_date": str(cert.to_date or "")})
    await session.commit()
    await session.refresh(cert)
    return await _certificate_out(session, cert)


async def _certificates(session: AsyncSession, column, value) -> list[dict]:
    rows = (await session.scalars(select(MedicalCertificate).where(column == value)
                                  .order_by(MedicalCertificate.created_at.desc()))).all()
    return [await _certificate_out(session, r) for r in rows]


async def _consents(session: AsyncSession, column, value) -> list[dict]:
    rows = (await session.scalars(select(ConsentForm).where(column == value)
                                  .order_by(ConsentForm.created_at.desc()))).all()
    return [await _consent_out(session, r) for r in rows]


@certificates_router.get("/visit/{visit_id}", response_model=PatientCertificates)
async def visit_certificates(visit_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role(*READ_ROLES))):
    return {"certificates": await _certificates(session, MedicalCertificate.visit_id, visit_id),
            "consent_forms": await _consents(session, ConsentForm.visit_id, visit_id)}


@certificates_router.get("/patient/{patient_id}", response_model=PatientCertificates)
async def patient_certificates(patient_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                               current_user: dict = Depends(require_role(*READ_ROLES))):
    """Every certificate and consent form on the patient record, cancelled ones included, newest first."""
    return {"certificates": await _certificates(session, MedicalCertificate.patient_id, patient_id),
            "consent_forms": await _consents(session, ConsentForm.patient_id, patient_id)}


async def _certificate(session: AsyncSession, certificate_id: uuid.UUID, *, lock: bool = False) -> MedicalCertificate:
    stmt = select(MedicalCertificate).where(MedicalCertificate.id == certificate_id)
    cert = await session.scalar(stmt.with_for_update() if lock else stmt)
    if cert is None:
        raise HTTPException(status_code=404, detail="Certificate not found")
    return cert


@certificates_router.post("/{certificate_id}/cancel", response_model=CertificateRead)
async def cancel_certificate(certificate_id: uuid.UUID, payload: CancelRequest,
                             session: AsyncSession = Depends(get_session),
                             current_user: dict = Depends(require_role("doctor", "hospital_admin"))):
    cert = await _certificate(session, certificate_id, lock=True)
    await _can_cancel(session, current_user, cert.doctor_id)
    if cert.status == "CANCELLED":
        raise HTTPException(status_code=409, detail="Certificate is already cancelled")
    cert.status = "CANCELLED"
    cert.cancelled_at = datetime.now(timezone.utc)
    cert.cancelled_by = actor_id(current_user)
    cert.cancel_reason = payload.reason.strip()
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="medical_certificate",
                 resource_id=cert.id, patient_id=cert.patient_id, visit_id=cert.visit_id, reason=cert.cancel_reason)
    await session.commit()
    await session.refresh(cert)
    return await _certificate_out(session, cert)


@certificates_router.get("/{certificate_id}/pdf")
async def certificate_pdf(certificate_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                          current_user: dict = Depends(require_role(*READ_ROLES))):
    cert = await _certificate(session, certificate_id)
    hospital_name, _ = await hospital_context(session, current_user.get("tenant_schema"))
    snapshot = await svc.certificate_snapshot(session, cert, hospital_name)
    return await _pdf(session, current_user, document_type=DOCUMENT_TYPE_MEDICAL_CERTIFICATE, parent_id=cert.id,
                      snapshot=snapshot, render=svc.build_certificate_pdf, filename=cert.certificate_number)


# ── consent forms ─────────────────────────────────────────────────────────────

@consent_router.post("", response_model=ConsentFormRead, status_code=status.HTTP_201_CREATED)
async def create_consent_form(payload: ConsentFormCreate, session: AsyncSession = Depends(get_session),
                              current_user: dict = Depends(require_role("doctor"))):
    visit, doctor = await _doctor_visit(session, payload.visit_id, current_user)
    template = await _template(session, payload.template_id, "consent")
    patient = await session.get(Patient, visit.patient_id)
    today = await tenant_today(session)
    values = {**svc.patient_fields(patient, today), "date": svc.fmt_date(today),
              "procedure": payload.procedure_name.strip(), "doctor_name": doctor.full_name}
    form = ConsentForm(
        id=uuid.uuid4(), consent_number=await svc.next_consent_number(session), visit_id=visit.id,
        patient_id=visit.patient_id, doctor_id=doctor.id, template_id=template.id if template else None,
        procedure_name=payload.procedure_name.strip(),
        body=svc.render_body("consent", template.body if template else None, values),
        status="PENDING_SIGNATURE", created_by=actor_id(current_user))
    session.add(form)
    record_audit(session, current_user=current_user, action="CREATE", resource_type="consent_form",
                 resource_id=form.id, patient_id=visit.patient_id, visit_id=visit.id,
                 new_value={"number": form.consent_number, "procedure": form.procedure_name})
    await session.commit()
    await session.refresh(form)
    return await _consent_out(session, form)


async def _consent(session: AsyncSession, consent_id: uuid.UUID, *, lock: bool = False) -> ConsentForm:
    stmt = select(ConsentForm).where(ConsentForm.id == consent_id)
    form = await session.scalar(stmt.with_for_update() if lock else stmt)
    if form is None:
        raise HTTPException(status_code=404, detail="Consent form not found")
    return form


async def _record_signed(session: AsyncSession, current_user: dict, form: ConsentForm, *, via: str, data: bytes,
                         content_type: str, ext: str, signer_name: str, signer_relation: str,
                         witness_name: Optional[str]) -> dict:
    if form.status != "PENDING_SIGNATURE":
        raise HTTPException(status_code=409, detail=f"Consent form is {form.status.lower().replace('_', ' ')}")
    try:
        key, digest = await asyncio.to_thread(svc.store_signed_file, form.id, data, ext)
    except (DocumentStorageConflict, DocumentStorageError, OSError) as exc:
        raise HTTPException(status_code=503, detail="The file could not be stored; try again") from exc
    relation = signer_relation.strip().lower()
    form.status = "SIGNED"
    form.signed_via = via
    form.signed_file_key, form.signed_file_sha256, form.signed_file_type = key, digest, content_type
    form.signer_name = signer_name.strip()
    form.signer_relation = relation
    form.witness_name = (witness_name or "").strip() or None
    form.signed_at = datetime.now(timezone.utc)
    form.signature_recorded_by = actor_id(current_user)
    record_audit(session, current_user=current_user, action="SIGN", resource_type="consent_form",
                 resource_id=form.id, patient_id=form.patient_id, visit_id=form.visit_id,
                 new_value={"via": via, "signer_relation": relation, "file_sha256": digest})
    await session.commit()
    await session.refresh(form)
    return await _consent_out(session, form)


@consent_router.post("/{consent_id}/signature", response_model=ConsentFormRead)
async def sign_consent_form(consent_id: uuid.UUID, payload: ConsentSignature,
                            session: AsyncSession = Depends(get_session),
                            current_user: dict = Depends(require_role(*SIGN_ROLES))):
    """Signature drawn on screen by the patient, or by a guardian (``signer_relation`` other than ``self``)."""
    form = await _consent(session, consent_id, lock=True)
    try:
        png = svc.decode_signature(payload.signature_png)
    except svc.SignedFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await _record_signed(session, current_user, form, via="signature", data=png, content_type="image/png",
                                ext="png", signer_name=payload.signer_name, signer_relation=payload.signer_relation,
                                witness_name=payload.witness_name)


@consent_router.post("/{consent_id}/scan", response_model=ConsentFormRead)
async def upload_signed_consent(consent_id: uuid.UUID, file: UploadFile = File(...),
                                signer_name: str = Form(..., min_length=2, max_length=255),
                                signer_relation: str = Form("self", min_length=2, max_length=50),
                                witness_name: Optional[str] = Form(None, max_length=255),
                                session: AsyncSession = Depends(get_session),
                                current_user: dict = Depends(require_role(*SIGN_ROLES))):
    """The form printed, signed on paper and scanned (PDF, JPEG or PNG, up to 5 MB)."""
    form = await _consent(session, consent_id, lock=True)
    data = await file.read(svc.MAX_SCAN_BYTES + 1)
    try:
        content_type, ext = svc.check_scan(data)
    except svc.SignedFileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return await _record_signed(session, current_user, form, via="scan", data=data, content_type=content_type,
                                ext=ext, signer_name=signer_name, signer_relation=signer_relation,
                                witness_name=witness_name)


@consent_router.post("/{consent_id}/cancel", response_model=ConsentFormRead)
async def cancel_consent_form(consent_id: uuid.UUID, payload: CancelRequest,
                              session: AsyncSession = Depends(get_session),
                              current_user: dict = Depends(require_role("doctor", "hospital_admin"))):
    """Cancel an unsigned form, or record that a signed consent was withdrawn. The record is kept."""
    form = await _consent(session, consent_id, lock=True)
    await _can_cancel(session, current_user, form.doctor_id)
    if form.status == "CANCELLED":
        raise HTTPException(status_code=409, detail="Consent form is already cancelled")
    form.status = "CANCELLED"
    form.cancelled_at = datetime.now(timezone.utc)
    form.cancelled_by = actor_id(current_user)
    form.cancel_reason = payload.reason.strip()
    record_audit(session, current_user=current_user, action="CANCEL", resource_type="consent_form",
                 resource_id=form.id, patient_id=form.patient_id, visit_id=form.visit_id, reason=form.cancel_reason)
    await session.commit()
    await session.refresh(form)
    return await _consent_out(session, form)


@consent_router.get("/{consent_id}/pdf")
async def consent_form_pdf(consent_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                           current_user: dict = Depends(require_role(*READ_ROLES))):
    """The consent form: blank signature lines to print for paper signing, or with the on-screen signature."""
    form = await _consent(session, consent_id)
    signature = None
    if form.signed_via == "signature":
        try:
            signature = await asyncio.to_thread(svc.read_signed_file, form)
        except OSError as exc:
            raise HTTPException(status_code=503, detail="The signature file could not be read") from exc
    hospital_name, _ = await hospital_context(session, current_user.get("tenant_schema"))
    snapshot = await svc.consent_snapshot(session, form, hospital_name)
    return await _pdf(session, current_user, document_type=DOCUMENT_TYPE_CONSENT_FORM, parent_id=form.id,
                      snapshot=snapshot, render=lambda snap: svc.build_consent_pdf(snap, signature),
                      filename=form.consent_number)


@consent_router.get("/{consent_id}/signed-file")
async def consent_signed_file(consent_id: uuid.UUID, session: AsyncSession = Depends(get_session),
                              current_user: dict = Depends(require_role(*READ_ROLES))):
    """The scanned paper form or the signature image, checked against its stored checksum."""
    form = await _consent(session, consent_id)
    if not form.signed_file_key:
        raise HTTPException(status_code=404, detail="Nothing has been signed yet")
    try:
        data = await asyncio.to_thread(svc.read_signed_file, form)
    except OSError as exc:
        raise HTTPException(status_code=503, detail="The signed file could not be read") from exc
    ext = form.signed_file_key.rsplit(".", 1)[-1]
    return Response(content=data, media_type=form.signed_file_type or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{form.consent_number}-signed.{ext}"'})
