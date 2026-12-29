"""HMS-R036: a patient can be registered with an age and one name, and a duplicate shows enough to choose it."""
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.patients import list_patients, register_patient, update_patient
from app.api.v1.queue import list_queue
from app.schemas.patient import PatientCreate, PatientUpdate
from app.services import tariff
from app.services.patient_labels import age_text, estimated_dob
from tests.test_doctor_registration_a46 import ADMIN, _call, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _exec, _fetch, _run

NEXT_PHONE = iter(range(9000036001, 9000036999))


def _register(schema, **fields):
    data = {"first_name": "Testname", "gender": "female", "phone": str(next(NEXT_PHONE)), **fields}
    return _call(schema, lambda s: register_patient(PatientCreate(**data), session=s, current_user=ADMIN))


def _update(schema, patient, **fields):
    return _call(schema, lambda s: update_patient(patient.id, PatientUpdate(**fields), session=s, current_user=ADMIN))


@pytest.mark.parametrize("on, age, dob", [
    (date(2026, 3, 10), {"years": 34}, date(1992, 3, 10)),
    (date(2028, 2, 29), {"years": 3}, date(2025, 2, 28)),
    (date(2026, 3, 31), {"months": 1}, date(2026, 2, 28)),
    (date(2026, 1, 5), {"months": 14}, date(2024, 11, 5)),
    (date(2026, 1, 5), {"years": 0}, date(2026, 1, 5)),
    (date(2026, 1, 5), {}, None),
])
def test_the_estimated_birth_date_gives_the_same_age_back(on, age, dob):
    assert estimated_dob(on, **age) == dob
    if age.get("years", 0) >= 2:
        assert age_text(SimpleNamespace(dob=dob, dob_estimated=True), on) == f"{age['years']} y (est.)"


def test_age_only_is_kept_as_an_estimated_birth_date(tenant):  # noqa: F811
    today = _call(tenant, lambda s: tariff.tenant_today(s))
    adult = _register(tenant, age=34)
    assert (adult.dob, adult.dob_estimated, adult.age) == (estimated_dob(today, years=34), True, 34)
    baby = _register(tenant, age_months=7)
    assert (baby.dob, baby.dob_estimated, baby.age) == (estimated_dob(today, months=7), True, 0)
    exact = _register(tenant, dob=date(1990, 1, 2), age=36)
    assert (exact.dob, exact.dob_estimated) == (date(1990, 1, 2), False)
    unknown = _register(tenant)
    assert (unknown.dob, unknown.dob_estimated, unknown.age) == (None, False, None)


def test_a_later_birth_date_or_age_corrects_the_estimate_but_never_an_exact_date(tenant):  # noqa: F811
    today = _call(tenant, lambda s: tariff.tenant_today(s))
    patient = _register(tenant, age=34)
    moved = _update(tenant, patient, age=40)
    assert (moved.dob, moved.dob_estimated) == (estimated_dob(today, years=40), True)
    exact = _update(tenant, patient, dob=date(1986, 5, 4))
    assert (exact.dob, exact.dob_estimated) == (date(1986, 5, 4), False)
    assert _update(tenant, patient, age=20).dob == date(1986, 5, 4)


def test_a_patient_with_one_name(tenant):  # noqa: F811
    patient = _register(tenant, first_name="  Onename ")
    assert (patient.first_name, patient.last_name) == ("Onename", "")
    found = _call(tenant, lambda s: list_patients(q="Onename", include_inactive=False, skip=0, limit=20, session=s, _=ADMIN))
    assert [p.id for p in found] == [patient.id]
    _run(_exec(tenant, "INSERT INTO queue_tokens (id, patient_id, uhid, queue_type, token_date, token_scope, token_no, priority, status, issued_at)"
                       " VALUES (:i, :p, :u, 'consultation', CURRENT_DATE, 'r036', 1, 'normal', 'waiting', now())",
               i=uuid.uuid4(), p=patient.id, u=patient.uhid))
    queue = _call(tenant, lambda s: list_queue(queue_type=None, department_id=None, status_filter=None, session=s, _=ADMIN))
    assert [t.patient_name for t in queue] == ["Onename"]
    assert _update(tenant, patient, last_name=" Second ").last_name == "Second"


@pytest.mark.parametrize("wrong", [{"first_name": "  "}, {"age": -1}, {"age": 131}, {"age_months": 36}])
def test_wrong_names_and_ages_are_refused(wrong):
    with pytest.raises(ValidationError):
        PatientCreate(**{"first_name": "A", "gender": "male", "phone": "9000036000", **wrong})


def test_a_duplicate_says_the_age_and_sex_of_who_was_found(tenant):  # noqa: F811
    first = _register(tenant, first_name="Mother", age=50)
    with pytest.raises(HTTPException) as found:
        _register(tenant, first_name="Child", age=9, phone=first.phone)
    assert found.value.status_code == 409
    [match] = found.value.detail["duplicates"]
    assert (match["uhid"], match["patient_age"], match["patient_gender"]) == (first.uhid, "50 y (est.)", "female")
    child = _register(tenant, first_name="Child", age=9, phone=first.phone, override_duplicate=True)
    assert child.id != first.id


def test_migration_0140_keeps_the_dates_and_is_reversible(tenant):  # noqa: F811
    patient = _register(tenant, age=34)
    _alembic(tenant, "downgrade", "0139")
    assert _run(_fetch(tenant, "SELECT dob FROM patients WHERE id = :p", p=patient.id)) == [{"dob": patient.dob}]
    _alembic(tenant, "upgrade", "head")
    assert _run(_fetch(tenant, "SELECT dob_estimated FROM patients WHERE id = :p", p=patient.id)) == [{"dob_estimated": False}]
