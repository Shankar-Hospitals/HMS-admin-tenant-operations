"""Reopening a pharmacy order: the server says how far the dispense got and which bill it has."""
import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException

from app.api.v1.pharmacy import current_pharmacy_dispense, update_pharmacy_status
from app.schemas.pharmacy import PharmacyStatusUpdate
from tests.test_billing_carryovers_a50 import _call, _no_gateway, _pharmacy_bill, _user, tenant  # noqa: F401


def _current(tenant, queue_id, user=None):  # noqa: F811
    return _call(tenant, lambda s: current_pharmacy_dispense(
        queue_id, session=s, current_user=user or _user(tenant, "pharmacist")))


def test_returns_the_dispense_in_progress_with_its_open_bill(tenant):  # noqa: F811
    dispense, invoice, queue = _call(tenant, lambda s: _pharmacy_bill(s, tenant, billing_status="PENDING"))
    current = _current(tenant, queue.id)
    assert (current.dispense.id, current.dispense.status) == (dispense.id, "READY_FOR_BILLING")
    assert current.dispense.pharmacy_location_id == dispense.pharmacy_location_id
    assert (current.invoice.id, current.invoice.status, current.invoice.total) == (invoice.id, "pending", Decimal("118.00"))


def test_is_empty_once_the_order_is_cancelled(tenant):  # noqa: F811
    _, _, queue = _call(tenant, lambda s: _pharmacy_bill(s, tenant, billing_status="PENDING"))
    _call(tenant, lambda s: update_pharmacy_status(queue.id, PharmacyStatusUpdate(status="cancelled", notes="Duplicate order"),
                                                   session=s, current_user=_user(tenant, "pharmacist")))
    current = _current(tenant, queue.id)
    assert (current.dispense, current.invoice) == (None, None)


def test_another_tenants_dispense_is_not_returned(tenant):  # noqa: F811
    _, _, queue = _call(tenant, lambda s: _pharmacy_bill(s, tenant, billing_status="PENDING"))
    assert _current(tenant, queue.id, {**_user(tenant, "pharmacist"), "tenant_id": str(uuid.uuid4())}).dispense is None


def test_unknown_order_is_404(tenant):  # noqa: F811
    with pytest.raises(HTTPException) as exc:
        _current(tenant, uuid.uuid4())
    assert exc.value.status_code == 404
