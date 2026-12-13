"""
Operations Manager role.

Agreed scope: monitors operations across the hospital, but
  * sees no clinical content (consultation notes, diagnoses, prescriptions, vitals, lab result values,
    patient clinical history);
  * sees no billing or revenue (billing endpoints, invoice and revenue figures on the dashboard);
  * may run day-to-day operations: doctor schedules & slots, doctor disruptions, nurse roster, indent approval;
  * cannot manage staff users, integrations, templates or other settings.
Purchase-order and stock values stay visible (only billing & revenue are hidden).

The allow-list below is exact: adding the role to any other endpoint, or dropping it from one of these, fails.
"""
import uuid

import pytest

from app.main import app
from fastapi.routing import APIRoute

ROLE = "operations_manager"

ALLOWED = {
    ("GET", "/api/v1/admin/stats"),
    # front office (read only)
    ("GET", "/api/v1/appointments"), ("GET", "/api/v1/appointments/slots"),
    ("GET", "/api/v1/appointments/{appt_id}"), ("GET", "/api/v1/appointments/{appt_id}/history"),
    ("GET", "/api/v1/patients"), ("GET", "/api/v1/patients/{patient_id}"),
    ("GET", "/api/v1/queue"), ("GET", "/api/v1/queue/summary"),
    ("GET", "/api/v1/visits"), ("GET", "/api/v1/visits/{visit_id}"), ("GET", "/api/v1/visits/{visit_id}/tat"),
    ("GET", "/api/v1/visits/{visit_id}/routing"), ("GET", "/api/v1/routing/steps"),
    ("GET", "/api/v1/feedback"),
    # A-20: operational MIS reports (no revenue or collections)
    ("GET", "/api/v1/reports/mis/opd-census"), ("GET", "/api/v1/reports/mis/no-shows"),
    # reference data
    ("GET", "/api/v1/departments"), ("GET", "/api/v1/doctors"), ("GET", "/api/v1/doctors/{doctor_id}"),
    ("GET", "/api/v1/facilities"), ("GET", "/api/v1/users"), ("GET", "/api/v1/nurse-departments"),
    # doctor schedules & slots (manage)
    ("GET", "/api/v1/doctor-schedules"), ("POST", "/api/v1/doctor-schedules"),
    ("GET", "/api/v1/doctor-schedules/{schedule_id}"), ("PATCH", "/api/v1/doctor-schedules/{schedule_id}"),
    ("DELETE", "/api/v1/doctor-schedules/{schedule_id}"),
    ("GET", "/api/v1/doctor-schedules/{doctor_id}/exceptions"), ("POST", "/api/v1/doctor-schedules/{doctor_id}/exceptions"),
    ("PATCH", "/api/v1/doctor-schedules/{doctor_id}/exceptions/{exception_id}"),
    ("DELETE", "/api/v1/doctor-schedules/{doctor_id}/exceptions/{exception_id}"),
    ("GET", "/api/v1/doctor-schedules/{doctor_id}/availability"),
    # doctor disruptions (manage)
    ("POST", "/api/v1/schedule-disruptions/preview"), ("POST", "/api/v1/schedule-disruptions"),
    ("GET", "/api/v1/schedule-disruptions"), ("GET", "/api/v1/schedule-disruptions/{disruption_id}/appointments"),
    ("POST", "/api/v1/schedule-disruptions/{disruption_id}/undo"), ("POST", "/api/v1/schedule-disruptions/{disruption_id}/bulk"),
    ("GET", "/api/v1/schedule-disruptions/appointments/{appointment_id}/alternatives"),
    ("POST", "/api/v1/schedule-disruptions/appointments/{appointment_id}/move"),
    # nurse roster (manage)
    ("GET", "/api/v1/nurse-roster"), ("POST", "/api/v1/nurse-roster"), ("PATCH", "/api/v1/nurse-roster/{roster_id}"),
    ("GET", "/api/v1/nurse-roster/audit/history"),
    # indents (raise and approve)
    ("GET", "/api/v1/indents"), ("POST", "/api/v1/indents"), ("GET", "/api/v1/indents/stats"),
    ("PATCH", "/api/v1/indents/{req_id}/status"), ("PATCH", "/api/v1/indents/{req_id}/items"),
    ("PATCH", "/api/v1/indents/{req_id}/amount"),
}

# View-only pharmacy permissions (stock and purchasing). No dispensing queue (prescriptions), no sales/billing,
# no pharmacy dashboard or reports (sales value), no create/approve actions.
PHARMACY_PERMISSIONS = {
    "PHARMACY_INVENTORY_VIEW", "PHARMACY_STOCK_LEDGER_VIEW", "PHARMACY_QUARANTINE_VIEW", "PHARMACY_RECALL_VIEW",
    "PHARMACY_TRANSFER_VIEW", "INVENTORY_COUNT_VIEW", "PHARMACY_PO_VIEW", "PHARMACY_GRN_VIEW", "PHARMACY_SUPPLIER_VIEW",
    "PHARMACY_MASTER_VIEW",
}


def _roles(dependant) -> set[str]:
    out: set[str] = set()
    call = dependant.call
    if call is not None and getattr(call, "__name__", "") == "_check" and call.__closure__:
        for cell in call.__closure__:
            value = cell.cell_contents
            if isinstance(value, tuple) and all(isinstance(item, str) for item in value):
                out |= set(value)
    for dep in dependant.dependencies:
        out |= _roles(dep)
    return out


def _endpoints_for(role: str) -> set[tuple[str, str]]:
    found = set()
    for route in app.routes:
        if isinstance(route, APIRoute) and role in _roles(route.dependant):
            found |= {(method, route.path) for method in route.methods}
    return found


def test_operations_manager_reaches_exactly_the_agreed_endpoints():
    granted = _endpoints_for(ROLE)
    assert granted - ALLOWED == set(), f"not agreed: {sorted(granted - ALLOWED)}"
    assert ALLOWED - granted == set(), f"missing: {sorted(ALLOWED - granted)}"


@pytest.mark.parametrize("prefix", [
    "/api/v1/billing", "/api/v1/consultations", "/api/v1/prescriptions", "/api/v1/vitals", "/api/v1/lab",
    "/api/v1/clinical-alerts", "/api/v1/integrations", "/api/v1/notification-templates", "/api/v1/super",
    "/api/v1/tenants", "/api/v1/pharmacy/retail",
])
def test_no_billing_clinical_or_settings_endpoint_is_open_to_it(prefix):
    assert not [p for _, p in _endpoints_for(ROLE) if p.startswith(prefix)]


def test_it_is_read_only_on_patients_queue_appointments_and_visits():
    writes = {(m, p) for m, p in _endpoints_for(ROLE) if m != "GET"}
    for prefix in ("/api/v1/patients", "/api/v1/queue", "/api/v1/appointments", "/api/v1/visits", "/api/v1/routing",
                   "/api/v1/users", "/api/v1/doctors"):
        assert not [p for _, p in writes if p.startswith(prefix)], prefix
    assert ("GET", "/api/v1/patients/{patient_id}/history") not in _endpoints_for(ROLE)   # clinical history


def test_hospital_admin_can_create_the_role():
    from app.api.v1.users import MANAGEABLE_ROLES
    assert ROLE in MANAGEABLE_ROLES


def test_indent_approval_treats_it_as_an_approver():
    from app.api.v1.requisitions import _ADMIN_ROLES
    assert ROLE in _ADMIN_ROLES


# ── dashboard: operations figures, no billing or revenue ──────────────────────

def _stats(schema, role):
    from app.api.v1.admin import get_admin_stats
    from tests.test_walkins_a09 import _with_session

    from app.db.engine import tenant_schema_var

    async def go(s):
        tenant_schema_var.set(schema)
        return await get_admin_stats(session=s, current_user={"role": role, "sub": str(uuid.uuid4())})
    return _run(_with_session(schema, go))


def _run(coro):
    from tests.test_facilities_a06 import _run as run
    return run(coro)


def test_dashboard_hides_billing_and_revenue_from_the_operations_manager(tenant):
    ops = _stats(tenant, ROLE)
    admin = _stats(tenant, "hospital_admin")
    for field in ("revenue_today", "revenue_total", "invoices_paid_today", "invoices_draft"):
        assert getattr(ops, field) is None
        assert getattr(admin, field) is not None
    assert ops.visits_today == admin.visits_today and ops.lab_total == admin.lab_total


# ── pharmacy permissions granted by migration 0107 ────────────────────────────

def test_migration_grants_only_view_only_stock_and_purchasing_permissions():
    from tests.test_facilities_a06 import _fetch
    rows = _run(_fetch("public", "SELECT p.code FROM public.role_permissions rp JOIN public.permissions p"
                              " ON p.id = rp.permission_id WHERE rp.role = :r", r=ROLE))
    assert {row["code"] for row in rows} == PHARMACY_PERMISSIONS


from tests.test_walkins_a09 import tenant  # noqa: E402,F401
