"""HMS-R029: a new hospital sees what is still missing, and starts with a diagnosis list."""
import json
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException

from app.api.v1 import super_admin
from app.api.v1.master_data import search_icd10
from app.api.v1.setup_checklist import load_icd10, read_checklist
from app.services.hospital_day import hospital_today
from app.services.icd10_standard import load_standard_icd10, standard_codes
from app.services.notifications import TEMPLATE_KEYS, TemplateKey
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_billing_carryovers_a50 import _call, _user
from tests.test_dev_setup_a00 import super_admin_client  # noqa: F401
from tests.test_facilities_a06 import _drop, _exec, _fetch, _register, _run

ALL = ["doctors", "schedules", "tariffs", "icd10", "formulary", "stock", "lab_tests", "privacy_notice", "messages", "payments"]


@pytest.fixture(scope="module")
def tenant():
    schema = f"r029_{uuid.uuid4().hex[:8]}"
    tenant_id = _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        for feature in ("pharmacy", "lab", "whatsapp_sms", "razorpay"):
            _feature((schema, None, tenant_id), feature, True)
        [fac] = _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))
        yield schema, fac["id"], tenant_id
    finally:
        for table in ("tenant_communication_routes", "tenant_provider_connections", "tenant_features"):
            _run(_exec("public", f"DELETE FROM public.{table} WHERE tenant_id = :t", t=tenant_id))
        _run(_drop(schema))


def _feature(tenant, feature, on):
    _run(_exec("public", "INSERT INTO public.tenant_features (id, tenant_id, feature, enabled, created_at, updated_at)"
                         " VALUES (gen_random_uuid(), :t, :f, :e, now(), now())"
                         " ON CONFLICT (tenant_id, feature) DO UPDATE SET enabled = :e", t=tenant[2], f=feature, e=on))


def _read(tenant):
    return _call(tenant, lambda s: read_checklist(session=s, current_user=_user(tenant, "hospital_admin")))


def _items(tenant):
    return {i["key"]: (i["state"], i["detail"]) for i in _read(tenant)["items"]}


def test_every_item_is_red_until_it_is_ready(tenant):
    schema, facility, tenant_id = tenant
    today = _call(tenant, hospital_today)

    def run(sql, **params):
        _run(_exec(schema, sql, **params))

    def state(key):
        return _items(tenant)[key]

    # a fresh hospital: everything is missing
    result = _read(tenant)
    assert result["ready"] is False
    assert [(i["key"], i["state"]) for i in result["items"]] == [(k, "missing") for k in ALL]

    # doctors need a registration number
    doctor = uuid.uuid4()
    run("INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee) VALUES (:d, :u, 'Dr One', 'GM', 0)",
        d=doctor, u=uuid.uuid4())
    assert state("doctors") == ("missing", "No registration number, which prescriptions print: Dr One.")
    run("UPDATE doctors SET registration_number = 'KMC-1'")
    assert state("doctors") == ("ready", "1 doctor.")

    # clinic hours that ended yesterday do not count
    assert state("schedules") == ("missing", "No clinic hours: Dr One.")
    run("INSERT INTO doctor_schedules (id, doctor_id, facility_id, weekday, start_time, end_time, slot_duration_minutes,"
        " capacity, is_active, effective_to) VALUES (gen_random_uuid(), :d, :f, 0, '09:00', '12:00', 15, 1, true, :e)",
        d=doctor, f=facility, e=today - timedelta(days=1))
    assert state("schedules")[0] == "missing"
    run("UPDATE doctor_schedules SET effective_to = :e", e=today)
    assert state("schedules")[0] == "ready"

    # a fee on the doctor counts until a priced service is linked; then only today's price does
    assert state("tariffs") == ("missing", "No consultation fee: Dr One.")
    run("UPDATE doctors SET consultation_fee = 300")
    assert state("tariffs")[0] == "ready"
    service = uuid.uuid4()
    run("INSERT INTO services (id, code, name, category, doctor_id) VALUES (:s, 'CONS-1', 'Consultation', 'consultation', :d)",
        s=service, d=doctor)
    run("INSERT INTO service_prices (id, service_id, rate_plan_id, price, effective_from)"
        " SELECT gen_random_uuid(), :s, id, 300, :d FROM rate_plans WHERE is_default", s=service, d=today + timedelta(days=1))
    assert state("tariffs") == ("missing", "No consultation fee: Dr One.")
    run("UPDATE service_prices SET effective_from = :d", d=today)
    assert state("tariffs")[0] == "ready"
    run("INSERT INTO services (id, code, name, category) VALUES (gen_random_uuid(), 'PR-1', 'Dressing', 'procedure')")
    assert state("tariffs") == ("missing", "No price today: Dressing.")
    run("UPDATE services SET is_active = false WHERE code = 'PR-1'")

    # the diagnosis list is loaded with one click
    added = _call(tenant, lambda s: load_icd10(session=s, current_user=_user(tenant, "hospital_admin")))["added"]
    assert added == len(standard_codes()) > 10_000
    assert state("icd10") == ("ready", f"{added:,} codes.")

    # medicines: approved, and in stock
    product, generic, form, location = (uuid.uuid4() for _ in range(4))
    run("INSERT INTO departments (id, name) SELECT gen_random_uuid(), 'General'"
        " WHERE NOT EXISTS (SELECT 1 FROM departments)")
    run("INSERT INTO generic_medicines (id, code, name) VALUES (:g, 'PARA', 'Paracetamol')", g=generic)
    run("INSERT INTO dosage_forms (id, code, name, calculation_type) VALUES (:f, 'TABX', 'Tablet X', 'COUNT')", f=form)
    run("INSERT INTO medicine_products (id, code, generic_medicine_id, strength, dosage_form_id)"
        " VALUES (:p, 'PARA-500', :g, '500 mg', :f)", p=product, g=generic, f=form)
    run("INSERT INTO hospital_formulary (id, medicine_product_id, department_id, is_approved, is_active)"
        " SELECT gen_random_uuid(), :p, id, false, true FROM departments LIMIT 1", p=product)
    assert state("formulary")[0] == "missing"
    run("UPDATE hospital_formulary SET is_approved = true, is_prescribable = true")
    assert state("formulary") == ("ready", "1 medicine approved for prescribing.")
    assert state("stock")[0] == "missing"
    run("INSERT INTO pharmacy_locations (id, tenant_id, facility_id, location_code, location_name, location_type, active)"
        " VALUES (:l, :t, :f, 'MAIN', 'Main', 'PHARMACY', true)", l=location, t=tenant_id, f=facility)
    run("INSERT INTO inventory_batches (id, tenant_id, facility_id, pharmacy_location_id, medicine_id, batch_number,"
        " expiry_date, purchase_rate, received_quantity, available_quantity, reserved_quantity, status)"
        " VALUES (gen_random_uuid(), :t, :f, :l, :p, 'B1', :e, 1, 10, 10, 0, 'ACTIVE')",
        t=tenant_id, f=facility, l=location, p=product, e=today - timedelta(days=1))
    assert state("stock") == ("missing", "The pharmacy has no usable stock.")          # expired
    run("UPDATE inventory_batches SET expiry_date = :e", e=today + timedelta(days=90))
    assert state("stock") == ("ready", "1 medicine in stock.")

    run("INSERT INTO lab_test_master (id, code, name, price, is_active) VALUES (gen_random_uuid(), 'CBC', 'Blood count', 0, true)")
    assert state("lab_tests") == ("missing", "No price: Blood count.")
    run("UPDATE lab_test_master SET price = 250")
    assert state("lab_tests") == ("ready", "1 test, all with a price.")

    run("INSERT INTO privacy_notices (id, version, text_en, published_at) VALUES (gen_random_uuid(), 1, 'We keep your data safe', now())")
    assert state("privacy_notice") == ("ready", "Version 1 is published.")

    # a test account does not count as ready
    def connect(provider, capability, public, status="LIVE", environment="LIVE"):
        _run(_exec("public", "INSERT INTO public.tenant_provider_connections (id, tenant_id, provider, capability, environment,"
                             " status, credential_version, public_configuration, endpoint_id, created_at, updated_at) VALUES"
                             " (gen_random_uuid(), :t, :p, :c, :env, :s, 1, CAST(:j AS jsonb), :e, now(), now())",
                   t=tenant_id, p=provider, c=capability, env=environment, s=status, j=json.dumps(public), e=uuid.uuid4().hex))

    connect("msg91", "communication", {}, status="TEST")
    _run(_exec("public", "INSERT INTO public.tenant_communication_routes (id, tenant_id, channel, provider, environment)"
                         " VALUES (gen_random_uuid(), :t, 'SMS', 'msg91', 'LIVE')", t=tenant_id))
    assert state("messages") == ("missing", "No live SMS or WhatsApp account is chosen for patient messages.")
    _run(_exec("public", "UPDATE public.tenant_provider_connections SET status = 'LIVE' WHERE tenant_id = :t", t=tenant_id))
    needed = [k for k in TEMPLATE_KEYS if k not in (TemplateKey.OTP, TemplateKey.FEEDBACK_REQUEST, TemplateKey.LAB_REPORT_READY)]   # feedback is off
    assert state("messages") == ("missing", f"{len(needed)} messages have no template registered with the vendor.")
    for n, key in enumerate(needed):   # the last one first at another vendor, which does not count
        run("INSERT INTO notification_templates (id, template_key, channel, language, provider, provider_template_ref)"
            " VALUES (gen_random_uuid(), :k, 'sms', 'en', :p, 'ref')", k=str(key), p="twilio" if n == len(needed) - 1 else "msg91")
    assert state("messages") == ("missing", "1 message has no template registered with the vendor.")
    run("UPDATE notification_templates SET provider = 'msg91'")
    assert state("messages")[0] == "ready"

    assert _read(tenant)["ready"] is False
    connect("razorpay", "payment", {"key_id": "rzp_test"}, environment="TEST")
    assert state("payments")[0] == "missing"
    connect("razorpay", "payment", {"key_id": "rzp_live"})
    assert {k: v for k, v in _items(tenant).items() if v[0] != "ready"} == {}
    assert _read(tenant)["ready"] is True

    # one new doctor turns it red again
    run("INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee) VALUES (gen_random_uuid(), :u, 'Dr Two', 'GM', 0)",
        u=uuid.uuid4())
    assert [k for k, v in _items(tenant).items() if v[0] == "missing"] == ["doctors", "schedules", "tariffs"]

    # features that are switched off are not asked for
    for feature in ("pharmacy", "lab", "whatsapp_sms", "razorpay"):
        _feature(tenant, feature, False)
    assert [k for k, v in _items(tenant).items() if v[0] == "not_used"] == ["formulary", "stock", "lab_tests", "messages", "payments"]


def test_only_the_hospital_admin_may_see_and_load(tenant):
    from app.api.v1.setup_checklist import router
    for route in router.routes:
        [guard] = [d.call for d in route.dependant.dependencies if d.name == "current_user"]
        for role in ("doctor", "receptionist", "operations_manager"):
            with pytest.raises(HTTPException) as refused:
                _run(guard(_user(tenant, role)))
            assert refused.value.status_code == 403


def test_loading_again_keeps_the_hospitals_own_wording(tenant):
    schema = tenant[0]

    async def load(session):
        added = await load_standard_icd10(session, schema)
        await session.commit()
        return added

    _call(tenant, load)
    _run(_exec(schema, "UPDATE icd10_codes SET description = 'BP high', is_active = false WHERE code = 'I10'"))
    _run(_exec(schema, "DELETE FROM icd10_codes WHERE code = 'E11.9'"))
    assert _call(tenant, load) == 1
    assert _run(_fetch(schema, "SELECT description, is_active FROM icd10_codes WHERE code = 'I10'")) == [{"description": "BP high", "is_active": False}]
    with pytest.raises(ValueError):
        _call(tenant, lambda s: load_standard_icd10(s, 'x"; drop'))


def test_the_plain_diagnosis_is_found_in_the_long_list(tenant):
    def search(q):
        return [r.code for r in _call(tenant, lambda s: search_icd10(q=q, limit=20, session=s, _=None))]

    async def load(session):
        await load_standard_icd10(session, tenant[0])
        await session.commit()

    _call(tenant, load)
    assert search("type 2 diabetes")[0] == "E11"
    assert search("fever, unsp")[0] == "R50.9"
    assert search("J45")[0].startswith("J45")
    assert "K29.7" in search("gastritis")
    codes = [c for c, _ in standard_codes()]
    assert len(set(codes)) == len(codes) and max(map(len, codes)) <= 5


@pytest.mark.asyncio(loop_scope="module")
async def test_a_new_hospital_starts_with_the_diagnosis_list(super_admin_client, monkeypatch):  # noqa: F811
    client = super_admin_client["client"]

    def body(schema):
        return {"hospital_name": "R029 Hospital", "schema_name": schema, "contact_email": f"{schema}@example.test", "plan": "starter"}

    schema = f"r029n_{uuid.uuid4().hex[:8]}"
    resp = await client.post("/api/v1/super/hospitals", json=body(schema))
    assert resp.status_code == 201, resp.text
    super_admin_client["created"].append((resp.json()["id"], schema))
    [row] = await _fetch(schema, "SELECT count(*) AS n FROM icd10_codes")
    assert row["n"] == len(standard_codes())

    # if the list cannot be loaded, the half-made hospital is removed as when a migration fails
    async def broken(session, schema):
        raise RuntimeError("no list")

    async def quick(schema):
        return None

    monkeypatch.setattr(super_admin, "load_standard_icd10", broken)
    monkeypatch.setattr(super_admin, "migrate_tenant_schema", quick)
    failed = f"r029f_{uuid.uuid4().hex[:8]}"
    resp = await client.post("/api/v1/super/hospitals", json=body(failed))
    assert resp.status_code == 500
    assert await _fetch("public", "SELECT 1 FROM public.tenants WHERE schema_name = :s", s=failed) == []
    assert await _fetch("public", "SELECT 1 FROM information_schema.schemata WHERE schema_name = :s", s=failed) == []
