"""A-52: admin merges a duplicate patient into the record kept; the old UHID still finds it; undo is audited."""
import asyncio
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import queue as queue_api
from app.api.v1.patient_merges import list_merges, merge_patients, merge_preview, undo_merge
from app.api.v1.patients import list_patients, reactivate_patient
from app.api.v1.queue import issue_token
from app.schemas.patient_merge import PatientMergeCreate, PatientMergeUndo
from app.schemas.queue import QueueTokenCreate
from app.services import patient_merge as svc
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session


@pytest.fixture(scope="module")
def tenant():
    schema = f"a52_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    async def _none(*_a, **_k):
        return None

    monkeypatch.setattr(queue_api.ws_manager, "broadcast", _none)
    monkeypatch.setattr(queue_api, "tenant_razorpay_keys", _none)
    monkeypatch.setattr(queue_api, "ensure_feature_enabled", _none)


def _user(schema, role="hospital_admin"):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _patient(schema):
    pid, uhid = uuid.uuid4(), f"MG-{uuid.uuid4().hex[:8].upper()}"
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone)"
                       " VALUES (:p, :u, 'Test', 'Merge', 'other', '9000000052')", p=pid, u=uhid))
    return pid, uhid


def _closed_visit(schema, patient_id):
    doctor_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, 'Dr Merge', 'GM', 0)", d=doctor_id, u=uuid.uuid4()))
    payload = QueueTokenCreate(patient_id=patient_id, doctor_id=doctor_id, queue_type="registration")
    token = _call(schema, lambda s: issue_token(payload, session=s, current_user=_user(schema, "receptionist")))
    _run(_exec(schema, "UPDATE visits SET status = 'CLOSED' WHERE id = :v", v=token.visit_id))
    return token.visit_id


def _allergy(schema, patient_id, allergen):
    aid = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO patient_allergies (id, patient_id, allergen, allergy_type, severity, source,"
                       " is_active) VALUES (:i, :p, :a, 'drug', 'severe', 'manual', true)", i=aid, p=patient_id, a=allergen))
    return aid


def _merge(schema, source, target, user=None):
    return _call(schema, lambda s: merge_patients(
        PatientMergeCreate(source_patient_id=source, target_patient_id=target, reason="same person, two UHIDs"),
        session=s, current_user=user or _user(schema)))


def _owner(schema, table, row_id):
    [row] = _run(_fetch(schema, f"SELECT patient_id FROM {table} WHERE id = :i", i=row_id))
    return row["patient_id"]


def test_every_patient_table_is_moved_or_kept(tenant):
    rows = _run(_fetch(tenant, "SELECT DISTINCT table_name FROM information_schema.columns"
                               " WHERE table_schema = :s AND column_name = 'patient_id'", s=tenant))
    unlisted = {r["table_name"] for r in rows} - set(svc.MOVED_TABLES) - set(svc.KEPT_TABLES)
    assert unlisted == set(), f"decide whether a merge moves these: {unlisted}"


def test_merge_moves_everything_and_the_old_uhid_finds_the_kept_record(tenant):
    source, source_uhid = _patient(tenant)
    target, target_uhid = _patient(tenant)
    visit = _closed_visit(tenant, source)
    kept_visit = _closed_visit(tenant, target)
    penicillin = _allergy(tenant, source, "Penicillin")
    dup_allergy = _allergy(tenant, source, "Sulfa")
    _allergy(tenant, target, "sulfa")

    preview = _call(tenant, lambda s: merge_preview(source, target, session=s, current_user=_user(tenant)))
    assert preview["counts"]["visits"] == 1 and preview["counts"]["patient_allergies"] == 2
    assert _owner(tenant, "visits", visit) == source   # preview changes nothing

    record = _merge(tenant, source, target)
    assert record["status"] == "MERGED" and record["counts"]["visits"] == 1
    assert record["counts"][svc.ALLERGIES_OFF] == 1
    assert _owner(tenant, "visits", visit) == target and _owner(tenant, "visits", kept_visit) == target
    tokens = _run(_fetch(tenant, "SELECT patient_id FROM queue_tokens WHERE visit_id = :v", v=visit))
    assert [t["patient_id"] for t in tokens] == [target]
    assert _owner(tenant, "patient_allergies", penicillin) == target
    [dup] = _run(_fetch(tenant, "SELECT patient_id, is_active FROM patient_allergies WHERE id = :i", i=dup_allergy))
    assert (dup["patient_id"], dup["is_active"]) == (target, False)   # kept patient already has it: moved as history
    [p] = _run(_fetch(tenant, "SELECT is_active, merged_into_id FROM patients WHERE id = :i", i=source))
    assert (p["is_active"], p["merged_into_id"]) == (False, target)

    admin = _user(tenant, "receptionist")
    found = _call(tenant, lambda s: list_patients(q=source_uhid, include_inactive=False, skip=0, limit=20,
                                                  session=s, _=admin))
    assert [x.uhid for x in found] == [target_uhid]

    audit = _run(_fetch(tenant, "SELECT action, resource_type, new_value FROM audit_logs"
                                " WHERE resource_type IN ('patient_merge', 'patient') AND resource_id IN (:m, :s)",
                        m=str(record["id"]), s=str(source)))
    assert {(a["action"], a["resource_type"]) for a in audit} == {("MERGE", "patient_merge"), ("UPDATE", "patient")}
    # audit history is never rewritten
    assert _run(_fetch(tenant, "SELECT count(*) AS n FROM audit_logs WHERE patient_id = :s", s=source))[0]["n"] >= 1

    with pytest.raises(HTTPException) as exc:   # only the undo brings it back
        _call(tenant, lambda s: reactivate_patient(source, session=s, current_user=_user(tenant)))
    assert exc.value.status_code == 409


def test_undo_moves_back_only_what_the_merge_moved(tenant):
    source, source_uhid = _patient(tenant)
    target, _ = _patient(tenant)
    visit = _closed_visit(tenant, source)
    dup_allergy = _allergy(tenant, source, "Aspirin")
    _allergy(tenant, target, "ASPIRIN")
    record = _merge(tenant, source, target)
    later = _closed_visit(tenant, target)   # added after the merge

    undone = _call(tenant, lambda s: undo_merge(record["id"], PatientMergeUndo(reason="different people"),
                                                session=s, current_user=_user(tenant)))
    assert undone["status"] == "UNDONE" and undone["undo_reason"] == "different people"
    assert _owner(tenant, "visits", visit) == source and _owner(tenant, "visits", later) == target
    [dup] = _run(_fetch(tenant, "SELECT is_active FROM patient_allergies WHERE id = :i", i=dup_allergy))
    assert dup["is_active"] is True
    [p] = _run(_fetch(tenant, "SELECT is_active, merged_into_id FROM patients WHERE id = :i", i=source))
    assert (p["is_active"], p["merged_into_id"]) == (True, None)
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: undo_merge(record["id"], PatientMergeUndo(reason="again"), session=s,
                                           current_user=_user(tenant)))
    assert exc.value.status_code == 409
    audit = _run(_fetch(tenant, "SELECT action FROM audit_logs WHERE resource_type = 'patient_merge'"
                                " AND resource_id = :m", m=str(record["id"])))
    assert sorted(a["action"] for a in audit) == ["MERGE", "UNMERGE"]
    listed = _call(tenant, lambda s: list_merges(limit=50, session=s, current_user=_user(tenant)))
    assert any(m["id"] == record["id"] and m["status"] == "UNDONE" for m in listed)


def test_merge_refusals(tenant):
    a, _ = _patient(tenant)
    b, _ = _patient(tenant)
    c, _ = _patient(tenant)
    with pytest.raises(HTTPException) as exc:
        _merge(tenant, a, a)
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        _merge(tenant, a, uuid.uuid4())
    assert exc.value.status_code == 422
    # a visit in progress on the duplicate blocks the merge
    doctor_id = uuid.uuid4()
    _run(_exec(tenant, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, 'Dr Open', 'GM', 0)", d=doctor_id, u=uuid.uuid4()))
    _call(tenant, lambda s: issue_token(QueueTokenCreate(patient_id=c, doctor_id=doctor_id, queue_type="registration"),
                                        session=s, current_user=_user(tenant, "receptionist")))
    with pytest.raises(HTTPException) as exc:
        _merge(tenant, c, a)
    assert exc.value.status_code == 409 and "in progress" in exc.value.detail
    _merge(tenant, a, b)
    for src, tgt in ((a, c), (c, a)):   # already merged on either side
        with pytest.raises(HTTPException) as exc:
            _merge(tenant, src, tgt)
        assert exc.value.status_code == 409


def test_concurrent_merges_of_the_same_duplicate(tenant):
    """Two admins merging one duplicate into two different records at once: one wins, rows are not split."""
    for _ in range(3):
        source, _u = _patient(tenant)
        t1, _u1 = _patient(tenant)
        t2, _u2 = _patient(tenant)
        visit = _closed_visit(tenant, source)

        async def go():
            engine = _engine(tenant)
            maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

            async def one(target):
                async with maker() as s:
                    try:
                        await merge_patients(PatientMergeCreate(source_patient_id=source, target_patient_id=target,
                                                                reason="dup"), session=s, current_user=_user(tenant))
                        return "merged"
                    except HTTPException as exc:
                        return exc.status_code
            try:
                return await asyncio.gather(one(t1), one(t2))
            finally:
                await engine.dispose()

        assert sorted(map(str, _run(go()))) == ["409", "merged"]
        [p] = _run(_fetch(tenant, "SELECT merged_into_id FROM patients WHERE id = :i", i=source))
        assert _owner(tenant, "visits", visit) == p["merged_into_id"]
        assert len(_run(_fetch(tenant, "SELECT id FROM patient_merges WHERE source_patient_id = :s", s=source))) == 1


def test_migration_is_reversible():
    schema = f"a52m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0124")
        assert _run(_fetch(schema, "SELECT to_regclass('patient_merges') AS t")) == [{"t": None}]
        cols = _run(_fetch(schema, "SELECT column_name FROM information_schema.columns WHERE table_schema = :s"
                                   " AND table_name = 'patients' AND column_name = 'merged_into_id'", s=schema))
        assert cols == []
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))


def test_no_new_visit_or_booking_on_a_merged_record(tenant):
    source, _ = _patient(tenant)
    target, target_uhid = _patient(tenant)
    _merge(tenant, source, target)
    doctor_id = uuid.uuid4()
    _run(_exec(tenant, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee)"
                       " VALUES (:d, :u, 'Dr After', 'GM', 0)", d=doctor_id, u=uuid.uuid4()))
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: issue_token(QueueTokenCreate(patient_id=source, doctor_id=doctor_id,
                                                             queue_type="registration"),
                                            session=s, current_user=_user(tenant, "receptionist")))
    assert exc.value.status_code == 409 and target_uhid in exc.value.detail
    assert _run(_fetch(tenant, "SELECT count(*) AS n FROM visits WHERE patient_id = :s", s=source)) == [{"n": 0}]

    async def direct(s):   # the same guard used by appointment booking, check-in and POST /visits
        with pytest.raises(svc.MergeError):
            await svc.refuse_if_merged(s, source)
        await svc.refuse_if_merged(s, target)
    _call(tenant, direct)
