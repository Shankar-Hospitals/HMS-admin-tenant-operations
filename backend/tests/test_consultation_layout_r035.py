"""HMS-R035: each doctor chooses the consultation screen; the classic one stays until they do."""
import uuid

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.doctors import get_consultation_layout, set_consultation_layout
from app.schemas.doctor import ConsultationLayout
from tests.test_doctor_registration_a46 import _call, tenant  # noqa: F401
from tests.test_facilities_a06 import _alembic, _fetch, _run
from tests.test_opd_record_safety_r001_r003 import _allowed
from tests.test_referrals_a18 import _doctor


def _layout(schema, user):
    return _call(schema, lambda s: get_consultation_layout(session=s, current_user=user)).layout


def _choose(schema, user, layout):
    return _call(schema, lambda s: set_consultation_layout(ConsultationLayout(layout=layout), session=s, current_user=user))


def test_a_doctor_changes_only_their_own_screen(tenant):  # noqa: F811
    (_, first), (_, second) = _doctor(tenant, "Dr One"), _doctor(tenant, "Dr Two")
    assert (_layout(tenant, first), _layout(tenant, second)) == ("classic", "classic")
    _choose(tenant, first, "notes_first")
    assert (_layout(tenant, first), _layout(tenant, second)) == ("notes_first", "classic")
    _choose(tenant, first, "classic")
    assert _layout(tenant, first) == "classic"


def test_only_a_linked_doctor_has_a_layout_and_only_the_two_exist(tenant):  # noqa: F811
    with pytest.raises(HTTPException) as refused:
        _choose(tenant, {"sub": str(uuid.uuid4()), "role": "doctor", "tenant_schema": tenant}, "notes_first")
    assert refused.value.status_code == 404
    with pytest.raises(ValidationError):
        ConsultationLayout(layout="sideways")
    for method in ("GET", "PUT"):
        for role in ("doctor", "nurse", "receptionist", "hospital_admin"):
            assert _allowed(method, "/api/v1/doctors/me/consultation-layout", role) is (role == "doctor"), (method, role)


def test_migration_0139_is_reversible(tenant):  # noqa: F811
    columns = "SELECT 1 FROM information_schema.columns WHERE table_schema = :s AND column_name = 'consultation_layout'"
    _alembic(tenant, "downgrade", "0138")
    assert _run(_fetch(tenant, columns, s=tenant)) == []
    _alembic(tenant, "upgrade", "head")
    assert len(_run(_fetch(tenant, columns, s=tenant))) == 1
