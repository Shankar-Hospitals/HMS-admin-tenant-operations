"""HMS-R024: medicines typed but not saved are kept as a draft, which is never a prescription."""
import asyncio
import uuid

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1.consultations import create_consultation, update_consultation
from app.api.v1.prescriptions import (
    discard_prescription_draft, get_prescription, get_prescription_draft, get_patient_prescription_view, keep_prescription_draft,
)
from app.schemas.consultation import ConsultationCreate, ConsultationUpdate
from app.schemas.prescription import PrescriptionDraftForm
from tests.test_consultation_versions_a47 import _call, _staff
from tests.test_facilities_a06 import _alembic, _engine, _exec, _fetch, _run
from tests.test_opd_record_safety_r001_r003 import (  # noqa: F401
    _allowed, _colleague, _completed, _hand_over, _med, _prescribe, _quiet, _refused, _status, _visit, tenant,
)

HALF_FILLED = {"medicines": [{"name": "Amoxicillin", "dose": "", "duration": "5 days"}, {"name": ""}],
               "lab_tests": [{"test_id": "", "test_name": "cbc"}], "instructions": "Rest"}


def _keep(t, visit_id, user, form=HALF_FILLED):
    return _call(t, lambda s: keep_prescription_draft(visit_id, PrescriptionDraftForm(**form), session=s, current_user=user))


def _draft(t, visit_id, user):
    return _call(t, lambda s: get_prescription_draft(visit_id, session=s, current_user=user))


def _complete(t, visit_id, doctor):
    return _call(t, lambda s: update_consultation(visit_id, ConsultationUpdate(status="completed"), session=s, current_user=doctor))


def test_a_half_filled_form_comes_back_as_it_was_and_is_not_a_prescription(tenant):  # noqa: F811
    visit_id, doctor = _visit(tenant)
    assert _draft(tenant, visit_id, doctor) is None
    _keep(tenant, visit_id, doctor, {"medicines": [{"name": "Old"}]})
    _keep(tenant, visit_id, doctor)
    draft = _draft(tenant, visit_id, doctor)
    assert draft.form.model_dump() == HALF_FILLED and draft.saved_at and draft.saved_by_name
    _refused(404, lambda: _call(tenant, lambda s: get_prescription(visit_id, session=s, _=doctor)))
    _refused(404, lambda: _call(tenant, lambda s: get_patient_prescription_view(
        visit_id, session=s, current_user=doctor, facility_id=tenant["facility"])))
    for table in ("prescriptions", "lab_orders", "pharmacy_queue"):
        where = "visit_id = :v" if table != "pharmacy_queue" else "prescription_id IN (SELECT id FROM prescriptions WHERE visit_id = :v)"
        assert _run(_fetch(tenant["schema"], f"SELECT 1 FROM {table} WHERE {where}", v=visit_id)) == []


def test_saving_the_prescription_removes_the_draft_and_a_refused_save_keeps_it(tenant):  # noqa: F811
    visit_id, doctor = _visit(tenant)
    _keep(tenant, visit_id, doctor)
    _refused(422, lambda: _prescribe(tenant, visit_id, doctor, {"medicine": ""}))
    assert _draft(tenant, visit_id, doctor)
    _prescribe(tenant, visit_id, doctor, _med())
    assert _draft(tenant, visit_id, doctor) is None


def test_the_consultation_cannot_be_completed_over_unsaved_medicines(tenant):  # noqa: F811
    visit_id, doctor = _visit(tenant)
    _call(tenant, lambda s: create_consultation(ConsultationCreate(visit_id=visit_id, chief_complaint="Fever"),
                                                session=s, current_user=doctor))
    _prescribe(tenant, visit_id, doctor, _med())
    _keep(tenant, visit_id, doctor)
    assert "typed but not saved" in _refused(409, lambda: _complete(tenant, visit_id, doctor))
    assert _status(tenant, visit_id) == "IN_CONSULTATION"
    [consultation] = _run(_fetch(tenant["schema"], "SELECT status FROM consultations WHERE visit_id = :v", v=visit_id))
    assert consultation["status"] != "completed"
    _call(tenant, lambda s: discard_prescription_draft(visit_id, session=s, current_user=doctor))
    _complete(tenant, visit_id, doctor)
    assert _status(tenant, visit_id) == "CLOSED"


def test_no_draft_after_completion_or_cancellation(tenant):  # noqa: F811
    visit_id, doctor = _completed(tenant)
    _refused(409, lambda: _keep(tenant, visit_id, doctor))
    other, its_doctor = _visit(tenant, "CANCELLED")
    _refused(409, lambda: _keep(tenant, other, its_doctor))
    _call(tenant, lambda s: discard_prescription_draft(other, session=s, current_user=its_doctor))   # leaving stays possible


def test_only_the_assigned_doctor_reads_or_writes_it_and_it_moves_with_a_hand_over(tenant):  # noqa: F811
    visit_id, doctor = _visit(tenant)
    colleague = _colleague(tenant)
    _keep(tenant, visit_id, doctor)
    for call in (lambda: _draft(tenant, visit_id, colleague), lambda: _keep(tenant, visit_id, colleague),
                 lambda: _call(tenant, lambda s: discard_prescription_draft(visit_id, session=s, current_user=colleague))):
        _refused(403, call)
    for method in ("GET", "PUT", "DELETE"):
        for role in ("pharmacist", "nurse", "receptionist", "lab_technician", "billing_officer"):
            assert not _allowed(method, "/api/v1/prescriptions/{visit_id}/draft", role), (method, role)
    _hand_over(tenant, visit_id, colleague)
    assert _draft(tenant, visit_id, colleague).form.medicines[0]["name"] == "Amoxicillin"
    _refused(403, lambda: _draft(tenant, visit_id, doctor))


def test_an_oversized_form_is_refused():
    with pytest.raises(ValidationError):
        PrescriptionDraftForm(medicines=[{"name": "x" * 201_000}])
    with pytest.raises(ValidationError):
        PrescriptionDraftForm(medicines=[{}] * 101)


def test_keeping_a_draft_and_completing_at_once_never_leaves_a_draft_behind(tenant):  # noqa: F811
    for _ in range(4):
        visit_id, doctor = _visit(tenant)
        _call(tenant, lambda s: create_consultation(ConsultationCreate(visit_id=visit_id, chief_complaint="Fever"),
                                                    session=s, current_user=doctor))

        async def race():
            engine = _engine(tenant["schema"])
            maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

            async def run(fn):
                async with maker() as s:
                    return await fn(s)
            try:
                return await asyncio.gather(
                    run(lambda s: keep_prescription_draft(visit_id, PrescriptionDraftForm(**HALF_FILLED), session=s, current_user=doctor)),
                    run(lambda s: update_consultation(visit_id, ConsultationUpdate(status="completed"), session=s, current_user=doctor)),
                    return_exceptions=True)
            finally:
                await engine.dispose()
        kept, completed = _run(race())
        failed = [r for r in (kept, completed) if isinstance(r, BaseException)]
        assert len(failed) == 1 and isinstance(failed[0], HTTPException) and failed[0].status_code == 409, (kept, completed)
        assert bool(_run(_fetch(tenant["schema"], "SELECT 1 FROM prescription_drafts WHERE visit_id = :v", v=visit_id))) \
            == (_status(tenant, visit_id) == "IN_CONSULTATION")


def test_migration_0138_is_reversible(tenant):  # noqa: F811
    exists = "SELECT to_regclass(:t) IS NOT NULL AS there"
    name = f"{tenant['schema']}.prescription_drafts"
    _alembic(tenant["schema"], "downgrade", "0137")
    assert _run(_fetch(tenant["schema"], exists, t=name))[0]["there"] is False
    _alembic(tenant["schema"], "upgrade", "head")
    assert _run(_fetch(tenant["schema"], exists, t=name))[0]["there"] is True
