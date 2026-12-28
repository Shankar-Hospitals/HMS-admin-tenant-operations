"""A-29b: receptionists take payments at the counter; refunds, cancellations, credit notes and approvals stay
with billing officers and admins (decision 24 Dec)."""
import asyncio

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute

from app.main import app

RECEPTION_CAN = [
    ("POST", "/api/v1/billing"),
    ("POST", "/api/v1/billing/{invoice_id}/pay"),
    ("POST", "/api/v1/billing/{invoice_id}/payments"),
    ("GET", "/api/v1/billing/{invoice_id}/payments"),
    ("GET", "/api/v1/billing/visit/{visit_id}"),
    ("GET", "/api/v1/billing/queue-bills"),
    ("GET", "/api/v1/billing/{invoice_id}/receipt"),
    ("POST", "/api/v1/billing/{invoice_id}/sync-payment"),
    ("POST", "/api/v1/cash-shifts/open"),
]
RECEPTION_CANNOT = [
    ("POST", "/api/v1/billing/{invoice_id}/refund"),
    ("POST", "/api/v1/billing/{invoice_id}/cancel"),
    ("POST", "/api/v1/billing/{invoice_id}/credit-notes"),
    ("POST", "/api/v1/billing/approval-requests/{request_id}/approve"),
    ("POST", "/api/v1/billing/approval-requests/{request_id}/reject"),
    ("PUT", "/api/v1/billing/discount-limits/{role}"),
]


def _role_checks(method, path):
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path == path and method in route.methods:
            checks = [d.call for d in route.dependant.dependencies if getattr(d.call, "__qualname__", "").startswith("require_role.")]
            assert checks, f"{method} {path} has no role check"
            return checks
    raise AssertionError(f"route not found: {method} {path}")


def _allowed(method, path, role):
    try:
        for check in _role_checks(method, path):
            asyncio.run(check(current_user={"role": role}))
        return True
    except HTTPException as exc:
        assert exc.status_code == 403
        return False


@pytest.mark.parametrize("method,path", RECEPTION_CAN)
def test_receptionist_can_take_payment(method, path):
    assert _allowed(method, path, "receptionist")


@pytest.mark.parametrize("method,path", RECEPTION_CANNOT)
def test_refunds_cancellations_and_approvals_stay_with_billing(method, path):
    assert not _allowed(method, path, "receptionist")
    assert _allowed(method, path, "hospital_admin")
