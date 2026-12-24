"""A-58: the prescription as shown to the patient on the consulting room's second display (PostgreSQL)."""
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1 import prescriptions as prescriptions_api
from app.api.v1.patient_clinical import get_patient_screen_settings, put_patient_screen_settings
from app.api.v1.prescriptions import get_patient_prescription_view
from app.main import app
from app.models.tenant.doctor import Doctor
from app.models.tenant.facility import Facility
from app.models.tenant.lab_order import LabOrder
from app.models.tenant.translation import DisplayTranslation
from app.models.tenant.audit_log import AuditLog
from app.schemas.patient_allergy import PatientScreenSettings
from app.schemas.prescription import MedicineItem
from app.schemas.visit import VisitRead
from app.services import translations
from app.services.visit_workflow import VisitStatus, VisitWorkflowService
from tests.test_prescription_safety_a26 import (  # noqa: F401  (ctx and _quiet are fixtures)
    DOCTOR, _allergy, _item, _prescribe, _quiet, _visit, ctx,
)

pytestmark = pytest.mark.asyncio(loop_scope="function")


async def _view(session, visit, user=DOCTOR, facility_id=None):
    return await get_patient_prescription_view(visit.id, session=session, current_user=user, facility_id=facility_id)


async def test_view_has_only_what_the_patient_needs(ctx):  # noqa: F811
    s, p = ctx["session"], ctx["products"]
    patient, visit = await _visit(s)
    await _allergy(s, patient, "Penicillin")
    free_text = MedicineItem(medicine="Herbal syrup", is_free_text=True, free_text_reason="INTERNAL free text",
                             dose="5 ml", frequency="1-0-1-0", duration="3 days",
                             timing_relative_to_food="After Food", instructions="Shake well")
    await _prescribe(s, visit, [_item(p["PCM"]), _item(p["AMOX"], reason="INTERNAL override"), free_text])
    s.add(LabOrder(id=uuid.uuid4(), visit_id=visit.id, uhid=visit.uhid, status="ordered",
                   tests=[{"test_name": "Complete blood count", "price": 300, "notes": "Fasting"}]))
    await s.commit()

    view = await _view(s, visit)
    assert view.patient_name == "Safety Check"
    assert [m.medicine for m in view.medicines] == ["Dolo", "Mox", "Herbal syrup"]   # the doctor's order
    syrup = view.medicines[2]
    assert (syrup.dose, syrup.frequency, syrup.duration, syrup.timing, syrup.instructions) == (
        "5 ml", "1-0-1-0", "3 days", "After Food", "Shake well")
    assert syrup.translation is None and view.language is None
    assert [(t.test_name, t.notes) for t in view.lab_tests] == [("Complete blood count", "Fasting")]
    shown = view.model_dump_json()
    for hidden in ("INTERNAL", "Penicillin", "300", "warning", "override", visit.uhid):
        assert hidden not in shown


async def test_view_adds_the_patients_language(ctx):  # noqa: F811
    s, p = ctx["session"], ctx["products"]
    patient, visit = await _visit(s)
    patient.preferred_language = "kn"
    await translations.set_second_language(s, "kn", updated_by=None)
    for kind, key, text in (("frequency", "bd", "ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ"), ("label", "days", "ದಿನಗಳು")):
        s.add(DisplayTranslation(id=uuid.uuid4(), language="kn", kind=kind, source_key=key, text=text))
    await s.commit()
    await _prescribe(s, visit, [_item(p["PCM"])])

    view = await _view(s, visit)
    assert view.language == "kn"
    dolo = view.medicines[0]
    assert dolo.frequency == "BD" and dolo.translation.frequency == "ದಿನಕ್ಕೆ ಎರಡು ಬಾರಿ"
    assert dolo.translation.duration == "5 ದಿನಗಳು" and dolo.translation.medicine is None


async def test_no_saved_prescription_is_404(ctx):  # noqa: F811
    s = ctx["session"]
    _, visit = await _visit(s)
    with pytest.raises(HTTPException) as exc:
        await _view(s, visit)
    assert exc.value.status_code == 404


async def test_only_the_visits_doctor_can_show_it(ctx):  # noqa: F811
    s, p = ctx["session"], ctx["products"]
    _, visit = await _visit(s)
    await _prescribe(s, visit, [_item(p["PCM"])])
    facility = Facility(id=uuid.uuid4(), name="Main", code="MAIN")
    s.add(facility)
    mine, other = uuid.uuid4(), uuid.uuid4()
    doctors = [Doctor(id=uuid.uuid4(), user_id=user_id, full_name=name, specialization="General", is_active=True)
               for user_id, name in ((mine, "Dr Mine"), (other, "Dr Other"))]
    s.add_all(doctors)
    await s.flush()
    visit.facility_id, visit.doctor_id = facility.id, doctors[0].id
    await s.commit()

    view = await _view(s, visit, {**DOCTOR, "sub": str(mine)}, facility.id)
    assert view.doctor_name == "Dr Mine"
    with pytest.raises(HTTPException) as exc:
        await _view(s, visit, {**DOCTOR, "sub": str(other)}, facility.id)
    assert exc.value.status_code == 404


async def test_route_is_limited_to_prescribers():
    route = next(r for r in prescriptions_api.router.routes if r.path == "/{visit_id}/patient-view")
    guard = next(d.call for d in route.dependant.dependencies if d.name == "current_user")
    roles = next(c.cell_contents for c in guard.__closure__ if isinstance(c.cell_contents, tuple))
    assert set(roles) == {"doctor", "hospital_admin"}
    assert any(getattr(r, "path", "") == "/api/v1/prescriptions/{visit_id}/patient-view" for r in app.routes)


async def test_hospital_turns_the_screen_on(ctx):  # noqa: F811
    s = ctx["session"]
    admin = {**DOCTOR, "role": "hospital_admin"}
    assert await get_patient_screen_settings(session=s, _=DOCTOR) == {
        "enabled": False, "suggest_from_notes": False}   # off until chosen
    await put_patient_screen_settings(PatientScreenSettings(enabled=True), session=s, current_user=admin)
    assert (await get_patient_screen_settings(session=s, _=DOCTOR))["enabled"] is True
    audit = (await s.execute(select(AuditLog).where(AuditLog.resource_type == "hospital_setting"))).scalar_one()
    assert (audit.old_value, audit.new_value) == ({"value": False}, {"value": True})


async def test_visit_read_has_the_time_the_patient_was_called_in(ctx):  # noqa: F811
    s = ctx["session"]
    _, visit = await _visit(s)
    assert VisitRead.model_validate(visit).consultation_started_at is None
    visit.status = "WAITING_FOR_DOCTOR"
    await VisitWorkflowService.transition(s, visit, VisitStatus.IN_CONSULTATION, None, "test")
    assert VisitRead.model_validate(visit).consultation_started_at == visit.consultation_started_at is not None
