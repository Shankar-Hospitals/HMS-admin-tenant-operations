"""HMS-R031: visits saved under a retired status name can still be read and found."""
import pytest

from app.api.v1.patients import get_patient_history
from app.api.v1.visits import get_visit, list_visits
from tests.test_billing_carryovers_a50 import _bill, _call, _no_gateway, _user, tenant  # noqa: F401
from tests.test_facilities_a06 import _exec, _fetch, _run


@pytest.mark.parametrize("old, means", [
    ("closed", "CLOSED"), ("dispatched_lab", "CONSULTATION_COMPLETED"), ("dispatched_both", "CONSULTATION_COMPLETED"),
    ("billing_pending", "CONSULTATION_COMPLETED"), ("vitals_done", "WAITING_FOR_DOCTOR")])
def test_an_old_visit_still_opens(tenant, old, means):  # noqa: F811
    invoice = _bill(tenant, 100)
    [row] = _run(_fetch(tenant[0], "SELECT v.id AS visit_id, v.patient_id FROM visits v JOIN invoices i ON i.visit_id = v.id WHERE i.id = :i", i=invoice))
    _run(_exec(tenant[0], "UPDATE visits SET status = :s WHERE id = :v", s=old, v=row["visit_id"]))
    admin = _user(tenant, "hospital_admin")
    assert _call(tenant, lambda s: get_visit(row["visit_id"], session=s, _=admin)).id == row["visit_id"]
    history = _call(tenant, lambda s: get_patient_history(row["patient_id"], session=s, _=admin))
    assert [h.visit_id for h in history] == [row["visit_id"]]
    found = _call(tenant, lambda s: list_visits(patient_id=row["patient_id"], status_filter=None, department_id=None,
                                                open_only=False, session=s, current_user=admin))
    assert [(v.id, v.status.value) for v in found] == [(row["visit_id"], means)]
