"""A-64: a specialist reviews and signs an opinion; the visit's doctor keeps the patient and closes the case."""
import asyncio
import io
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.v1 import consultations
from app.api.v1 import specialist_opinions as api
from app.api.v1.queue import issue_token
from app.api.v1.visits import list_visits
from app.models.tenant.visit import Visit
from app.schemas.consultation import ConsultationUpdate
from app.schemas.queue import QueueTokenCreate
from app.schemas.specialist_opinion import OpinionCreate, OpinionDraft, OpinionFees, OpinionReason, OpinionSign
from app.services import specialist_opinions as svc
from app.services import visit_test_wait
from app.services.consultation_completion import complete_consultation
from app.services.document_storage import LocalFileDocumentStorage
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _engine, _exec, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

D = Decimal


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, "PNG")
    return buffer.getvalue()


PNG = _png()


@pytest.fixture(scope="module")
def tenant():
    schema = f"a64_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _quiet(monkeypatch, tmp_path):
    async def _none(*_a, **_k):
        return None

    monkeypatch.setattr(api.ws_manager, "broadcast", _none)
    storage = LocalFileDocumentStorage("opinions")
    storage._root = tmp_path
    monkeypatch.setattr(svc, "file_storage", storage)


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def _fails(schema, status, fn, text=""):
    with pytest.raises(HTTPException) as exc:
        _call(schema, fn)
    assert exc.value.status_code == status, exc.value.detail
    assert text in str(exc.value.detail)


def _user(schema, role, sub=None):
    return {"sub": str(sub or uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _department(schema, name="Cardiology"):
    department_id = uuid.uuid4()
    _run(_exec(schema, "INSERT INTO departments (id, name, is_active) VALUES (:i, :n, true)", i=department_id,
               n=name))
    return department_id


def _doctor(schema, name, fee="0", department=None):
    doctor_id, user_id = uuid.uuid4(), uuid.uuid4()
    _run(_exec(schema, "INSERT INTO doctors (id, user_id, full_name, specialization, consultation_fee, department_id,"
                       " registration_number, registration_council)"
                       " VALUES (:d, :u, :n, 'Spec', :f, :dep, 'KMC-1', 'Karnataka Medical Council')",
               d=doctor_id, u=user_id, n=name, f=D(fee), dep=department))
    return doctor_id, _user(schema, "doctor", user_id)


def _visit(schema, doctor_id):
    patient_id, visit_id, uhid = uuid.uuid4(), uuid.uuid4(), f"OP-{uuid.uuid4().hex[:8]}"
    _run(_exec(schema, "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone, dob)"
                       " VALUES (:p, :u, 'Test', 'Opinion', 'female', '9000000064', '1970-05-01')", p=patient_id, u=uhid))
    _run(_exec(schema, "INSERT INTO visits (id, facility_id, patient_id, uhid, doctor_id, status)"
                       " VALUES (:v, (SELECT id FROM facilities WHERE is_default), :p, :u, :d, 'IN_CONSULTATION')",
               v=visit_id, p=patient_id, u=uhid, d=doctor_id))
    _run(_exec(schema, "INSERT INTO consultations (id, visit_id, uhid, status, chief_complaint, notes)"
                       " VALUES (:i, :v, :u, 'draft', 'Chest pain', 'Pain on exertion')", i=uuid.uuid4(), v=visit_id, u=uhid))
    return visit_id


def _facility(schema):
    return _run(_fetch(schema, "SELECT id FROM facilities WHERE is_default"))[0]["id"]


def _ask(schema, visit_id, user, to=None, department=None, urgency="routine"):
    return _call(schema, lambda s: api.request_opinion(OpinionCreate(
        visit_id=visit_id, to_doctor_id=to, to_department_id=department, question="Is this ECG ischaemic?",
        urgency=urgency), session=s, current_user=user))


def _do(schema, route, opinion_id, user, *args):
    return _call(schema, lambda s: route(opinion_id, *args, session=s, current_user=user))


def _desk(schema, route, opinion_id, *args):
    facility = _facility(schema)
    return _call(schema, lambda s: route(opinion_id, *args, session=s, current_user=_user(schema, "receptionist"),
                                         facility_id=facility))


def _reception(schema, opinion_id):
    facility = _facility(schema)
    rows = _call(schema, lambda s: api.reception_opinions(session=s, _={}, facility_id=facility))
    return {r["kind"]: r for r in rows if r["id"] == opinion_id}


SIGN = OpinionSign(findings="No acute changes", advice="Repeat in a week", suggested_medicines="Tab. Aspirin 75 mg")


def _in_facility(schema, user):
    [row] = _run(_fetch(schema, "SELECT id FROM public.tenants WHERE schema_name = :s", s=schema))
    return {**user, "facility_id": str(_facility(schema)), "tenant_id": str(row["id"])}


def _complete(schema, visit_id, user):
    user = _in_facility(schema, user)

    async def go(s):
        await complete_consultation(s, visit_id, user)
        await s.commit()
    _run(_exec(schema, "UPDATE consultations SET status = 'completed' WHERE visit_id = :v", v=visit_id))
    _call(schema, go)


def _lines(schema, visit_id):
    return _run(_fetch(schema, "SELECT l.description, l.total, l.source_ref, i.total AS bill FROM invoice_lines l"
                               " JOIN invoices i ON i.id = l.invoice_id WHERE i.visit_id = :v", v=visit_id))


@pytest.fixture(scope="module")
def pair(tenant):
    department = _department(tenant)
    gp, specialist = _doctor(tenant, "GP One"), _doctor(tenant, "Heart One", fee="600", department=department)
    return {"gp": gp, "specialist": specialist, "department": department}


def test_a_reports_only_opinion_goes_back_to_the_gp_who_closes_the_case(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    visit_id = _visit(tenant, gp_id)
    opinion = _ask(tenant, visit_id, gp, to=sp_id, urgency="urgent")
    assert (opinion.status, opinion.to_doctor_name, opinion.to_department_name) == ("REQUESTED", "Heart One", "Cardiology")
    _fails(tenant, 409, lambda s: api.request_opinion(OpinionCreate(
        visit_id=visit_id, to_doctor_id=sp_id, question="again"), session=s, current_user=gp), "already asked")

    incoming = _call(tenant, lambda s: api.incoming_requests(session=s, current_user=sp))
    assert opinion.id in [o.id for o in incoming]
    case = _do(tenant, api.opinion_case, opinion.id, sp)
    assert case["notes"] == "Pain on exertion" and case["clinical"]["chief_complaint"] == "Chest pain"
    assert "9000000064" not in str(case)                                      # no phone number

    # the case is not closed while the opinion is awaited
    with pytest.raises(HTTPException) as exc:
        _complete(tenant, visit_id, gp)
    assert exc.value.status_code == 409 and "Dr. Heart One is still awaited" in exc.value.detail

    # an unsigned draft is the specialist's own
    _do(tenant, api.save_opinion_draft, opinion.id, sp, OpinionDraft(findings="thinking"))
    assert _do(tenant, api.opinion_case, opinion.id, sp)["opinion"].findings == "thinking"
    [seen] = _call(tenant, lambda s: api.visit_opinions(visit_id, session=s, current_user=gp))
    assert seen.findings is None
    assert _do(tenant, api.opinion_case, opinion.id, gp)["opinion"].findings is None

    signed = _do(tenant, api.sign_opinion, opinion.id, sp, SIGN)
    assert (signed.status, signed.signed_name, signed.fee, signed.billing_status) == ("ANSWERED", "Heart One", D(0), "NONE")
    assert signed.signed_registration == "Reg. No. KMC-1 (Karnataka Medical Council)"
    for route, args in ((api.sign_opinion, (SIGN,)), (api.save_opinion_draft, (OpinionDraft(findings="changed"),))):
        _fails(tenant, 409, lambda s: route(opinion.id, *args, session=s, current_user=sp), "already answered")

    with pytest.raises(HTTPException) as exc:
        _complete(tenant, visit_id, gp)
    assert "mark it as read" in exc.value.detail
    mine = _call(tenant, lambda s: api.my_requests(session=s, current_user=gp))
    assert opinion.id in [o.id for o in mine]
    [seen] = _call(tenant, lambda s: api.visit_opinions(visit_id, session=s, current_user=gp))
    assert (seen.findings, seen.suggested_medicines) == ("No acute changes", "Tab. Aspirin 75 mg")
    assert _do(tenant, api.mark_opinion_read, opinion.id, gp).read_at
    _complete(tenant, visit_id, gp)
    [row] = _run(_fetch(tenant, "SELECT status, doctor_id FROM visits WHERE id = :v", v=visit_id))
    assert (row["status"], row["doctor_id"]) == ("CLOSED", gp_id)
    assert _lines(tenant, visit_id) == []                                     # no charge for a reports-only review


def test_only_the_right_doctor_can_act(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    _, stranger = _doctor(tenant, "Stranger")
    visit_id = _visit(tenant, gp_id)
    for user in (stranger, sp):                                               # only the visit's doctor asks
        _fails(tenant, 403, lambda s: api.request_opinion(OpinionCreate(
            visit_id=visit_id, to_doctor_id=sp_id, question="abc"), session=s, current_user=user))
    _fails(tenant, 422, lambda s: api.request_opinion(OpinionCreate(
        visit_id=visit_id, to_doctor_id=gp_id, question="abc"), session=s, current_user=gp), "another doctor")
    with pytest.raises(ValidationError):
        OpinionCreate(visit_id=visit_id, question="no one named")
    opinion = _ask(tenant, visit_id, gp, to=sp_id)

    for user in (stranger, gp):                                               # only the one asked answers
        _fails(tenant, 403, lambda s: api.sign_opinion(opinion.id, SIGN, session=s, current_user=user))
    _fails(tenant, 404, lambda s: api.opinion_case(opinion.id, session=s, current_user=stranger))
    _fails(tenant, 404, lambda s: api.visit_opinions(visit_id, session=s, current_user=sp))
    for user in (stranger, sp):                                               # only the visit's doctor cancels or reads
        _fails(tenant, 403, lambda s: api.cancel_opinion(opinion.id, OpinionReason(reason="not needed"), session=s,
                                                         current_user=user))

    declined = _do(tenant, api.decline_opinion, opinion.id, sp, OpinionReason(reason="In theatre all day"))
    assert (declined.status, declined.close_reason) == ("DECLINED", "In theatre all day")
    _fails(tenant, 404, lambda s: api.opinion_case(opinion.id, session=s, current_user=sp))
    again = _ask(tenant, visit_id, gp, to=sp_id)                              # and the GP can ask again
    _do(tenant, api.cancel_opinion, again.id, gp, OpinionReason(reason="Not needed"))
    _complete(tenant, visit_id, gp)
    _fails(tenant, 409, lambda s: api.request_opinion(OpinionCreate(
        visit_id=visit_id, to_doctor_id=sp_id, question="abc"), session=s, current_user=gp), "in consultation")


def _close_case(schema, visit_id, opinion_id, gp):
    _do(schema, api.mark_opinion_read, opinion_id, gp)
    _complete(schema, visit_id, gp)


def _patient_of(schema, visit_id):
    return _run(_fetch(schema, "SELECT patient_id FROM visits WHERE id = :v", v=visit_id))[0]["patient_id"]


def _token(schema, patient_id, doctor_id, department_id, priority="normal"):
    return _call(schema, lambda s: issue_token(QueueTokenCreate(
        patient_id=patient_id, doctor_id=doctor_id, department_id=department_id, queue_type="consultation",
        priority=priority), session=s, current_user=_user(schema, "receptionist")))


SEE = OpinionSign(visit_needed="routine")
SEE_URGENT = OpinionSign(visit_needed="urgent", findings="Needs an echo now")


def test_seeing_the_patient_is_a_new_visit_after_the_main_doctor_closes_the_case(tenant, pair):
    (gp_id, gp), (sp_id, sp), department = pair["gp"], pair["specialist"], pair["department"]
    visit_id = _visit(tenant, gp_id)
    opinion = _ask(tenant, visit_id, gp, to=sp_id)
    signed = _do(tenant, api.sign_opinion, opinion.id, sp, SEE)
    assert (signed.status, signed.visit_needed, signed.findings, signed.billing_status) == ("ANSWERED", "routine", None, "NONE")
    assert _reception(tenant, opinion.id) == {}                               # first back to the main doctor
    [seen] = _call(tenant, lambda s: api.visit_opinions(visit_id, session=s, current_user=gp))
    assert seen.visit_needed == "routine"
    with pytest.raises(HTTPException) as exc:
        _complete(tenant, visit_id, gp)
    assert "mark it as read" in exc.value.detail
    _close_case(tenant, visit_id, opinion.id, gp)

    item = _reception(tenant, opinion.id)["see_specialist"]
    assert (item["ready"], item["doctor_id"], item["department_id"]) == (True, sp_id, department)
    assert "findings" not in item
    token = _token(tenant, _patient_of(tenant, visit_id), sp_id, department)
    assert token.visit_id != visit_id
    assert _lines(tenant, visit_id) == []                                     # nothing on the main doctor's visit
    [line] = _lines(tenant, token.visit_id)                                   # the specialist's normal fee, on their own visit
    assert line["total"] == D("600.00")
    assert _reception(tenant, opinion.id) == {}                               # arranged: off the list


def test_an_urgent_patient_goes_to_the_front_of_the_specialists_queue_paid_or_not(tenant, pair):
    (gp_id, gp), (_, _), department = pair["gp"], pair["specialist"], pair["department"]
    sp_id, sp = _doctor(tenant, "Heart Urgent", fee="600", department=department)
    ordinary = [_token(tenant, _patient_of(tenant, _visit(tenant, gp_id)), sp_id, department).visit_id for _ in range(2)]
    visit_id = _visit(tenant, gp_id)
    opinion = _ask(tenant, visit_id, gp, to=sp_id)
    _do(tenant, api.sign_opinion, opinion.id, sp, SEE_URGENT)
    waiting = _reception(tenant, opinion.id)["see_specialist"]                # reception is warned before the case closes
    assert (waiting["ready"], waiting["main_doctor_name"], waiting["visit_needed"]) == (False, "GP One", "urgent")
    _close_case(tenant, visit_id, opinion.id, gp)
    assert _reception(tenant, opinion.id)["see_specialist"]["ready"] is True

    token = _token(tenant, _patient_of(tenant, visit_id), sp_id, department, priority="urgent")
    _run(_exec(tenant, "UPDATE visits SET status = 'WAITING_FOR_DOCTOR' WHERE doctor_id = :d", d=sp_id))
    queue = _call(tenant, lambda s: list_visits(patient_id=None, status_filter=None, department_id=None, open_only=False,
                                                session=s, current_user=sp))
    assert [v.id for v in queue] == [token.visit_id, *ordinary]               # the bill is still open
    [bill] = _run(_fetch(tenant, "SELECT status, paid_amount FROM invoices WHERE visit_id = :v", v=token.visit_id))
    assert bill == {"status": "draft", "paid_amount": D("0.00")}


def test_closing_the_case_refreshes_receptions_screen(tenant, pair, monkeypatch):
    (gp_id, gp) = pair["gp"]
    visit_id, sent, user = _visit(tenant, gp_id), [], _in_facility(tenant, gp)

    async def record(_schema, channel, message):
        sent.append((channel, message["event"], message["visit_id"]))
    monkeypatch.setattr(consultations.ws_manager, "broadcast", record)
    for status in ("draft", "completed"):
        _call(tenant, lambda s: consultations.update_consultation(
            visit_id, ConsultationUpdate(status=status, notes="Seen"), session=s, current_user=user))
    assert sent == [("visit:update", "consultation_completed", str(visit_id))]


def test_a_later_appointment_or_a_refusal_takes_the_patient_off_the_list(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    booked, refused = [], []
    for ids in (booked, refused):
        visit_id = _visit(tenant, gp_id)
        opinion = _ask(tenant, visit_id, gp, to=sp_id)
        _do(tenant, api.sign_opinion, opinion.id, sp, SEE)
        _close_case(tenant, visit_id, opinion.id, gp)
        ids += [visit_id, opinion.id]
    book = "INSERT INTO appointments (id, patient_id, uhid, doctor_id, slot_time, status, type, channel, appt_type, facility_id)" \
           " SELECT :i, patient_id, uhid, :d, now() + interval '7 days', :s, 'phone', 'phone', 'opd', facility_id" \
           " FROM visits WHERE id = :v"
    _run(_exec(tenant, book, i=uuid.uuid4(), d=gp_id, s="scheduled", v=booked[0]))      # another doctor: still to arrange
    _run(_exec(tenant, book, i=uuid.uuid4(), d=sp_id, s="cancelled", v=booked[0]))
    assert _reception(tenant, booked[1])
    _run(_exec(tenant, book, i=uuid.uuid4(), d=sp_id, s="scheduled", v=booked[0]))
    assert _reception(tenant, booked[1]) == {}

    _desk(tenant, api.patient_declines, refused[1], OpinionReason(reason="Will think about it"))
    assert _reception(tenant, refused[1]) == {}
    [seen] = _call(tenant, lambda s: api.visit_opinions(refused[0], session=s, current_user=gp))
    assert (seen.status, seen.visit_declined_reason) == ("ANSWERED", "Will think about it")
    facility = _facility(tenant)
    _fails(tenant, 409, lambda s: api.patient_declines(refused[1], OpinionReason(reason="again"), session=s,
                                                       current_user=_user(tenant, "receptionist"), facility_id=facility))


def test_a_reply_needs_findings_or_a_visit():
    with pytest.raises(ValidationError):
        OpinionSign(advice="Rest")
    assert OpinionSign(visit_needed="urgent").findings is None


def test_the_hospital_can_charge_for_a_report_review(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    admin = _user(tenant, "hospital_admin")
    put = lambda fee: _call(tenant, lambda s: api.put_opinion_fees(OpinionFees(review_fee=fee), session=s, current_user=admin))   # noqa: E731
    assert _call(tenant, lambda s: api.get_opinion_fees(session=s, _=admin)) == {"review_fee": D("0.00")}
    try:
        put(D("150"))
        visit_id = _visit(tenant, gp_id)
        opinion = _ask(tenant, visit_id, gp, to=sp_id)
        assert _do(tenant, api.sign_opinion, opinion.id, sp, SIGN).billing_status == "UNBILLED"
        assert _reception(tenant, opinion.id)["to_bill"]["fee"] == D("150.00")
        assert _lines(tenant, visit_id) == []                                 # nothing charged without reception
        _desk(tenant, api.bill_opinion, opinion.id)
        [line] = _lines(tenant, visit_id)
        assert (line["description"], line["total"]) == ("Specialist report review — Dr. Heart One", D("150.00"))
        other = _ask(tenant, _visit(tenant, gp_id), gp, to=sp_id)             # not charged twice: the new visit has a fee
        assert _do(tenant, api.sign_opinion, other.id, sp, SEE_URGENT).billing_status == "NONE"
    finally:
        put(D("0"))


def test_a_hand_over_moves_the_answer_to_the_new_doctor(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    new_id, new = _doctor(tenant, "Covering")
    visit_id = _visit(tenant, gp_id)
    opinion = _ask(tenant, visit_id, gp, to=sp_id)
    _run(_exec(tenant, "UPDATE visits SET doctor_id = :d WHERE id = :v", d=new_id, v=visit_id))
    _do(tenant, api.sign_opinion, opinion.id, sp, SIGN)
    _fails(tenant, 403, lambda s: api.mark_opinion_read(opinion.id, session=s, current_user=gp))
    assert opinion.id in [o.id for o in _call(tenant, lambda s: api.my_requests(session=s, current_user=new))]
    assert _do(tenant, api.mark_opinion_read, opinion.id, new).read_at


def test_files_are_checked_and_only_the_two_doctors_open_them(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    _, stranger = _doctor(tenant, "Nosy")
    opinion = _ask(tenant, _visit(tenant, gp_id), gp, to=sp_id)

    def upload(data, user=gp):
        return lambda s: api.attach_opinion_file(opinion.id, UploadFile(io.BytesIO(data)), "ECG", session=s, current_user=user)

    _fails(tenant, 422, upload(b"<script>"), "PDF, JPEG or PNG")
    _fails(tenant, 403, upload(PNG, sp))
    row = _call(tenant, upload(PNG))
    [shown] = _do(tenant, api.opinion_case, opinion.id, sp)["opinion"].files
    assert (shown.id, shown.label) == (row.id, "ECG")
    for user in (gp, sp):
        assert _call(tenant, lambda s: api.opinion_file(opinion.id, row.id, session=s, current_user=user)).body == PNG
    _fails(tenant, 404, lambda s: api.opinion_file(opinion.id, row.id, session=s, current_user=stranger))
    other = _ask(tenant, _visit(tenant, gp_id), gp, to=sp_id)                 # a file only opens through its own request
    _fails(tenant, 404, lambda s: api.opinion_file(other.id, row.id, session=s, current_user=sp))


def test_lab_results_are_shown_only_once_verified(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    visit_id, order_id = _visit(tenant, gp_id), uuid.uuid4()
    _run(_exec(tenant, "INSERT INTO lab_orders (id, visit_id, uhid, tests, status) VALUES"
                       " (:i, :v, 'U', '[{\"test_name\": \"Troponin\"}]', 'result_ready')", i=order_id, v=visit_id))
    _run(_exec(tenant, "INSERT INTO lab_results (id, lab_order_id, uhid, results) VALUES (:i, :o, 'U', '{\"TROP\": \"0.4\"}')",
               i=uuid.uuid4(), o=order_id))
    opinion = _ask(tenant, visit_id, gp, to=sp_id)
    [lab] = _do(tenant, api.opinion_case, opinion.id, sp)["lab_orders"]
    assert (lab["status"], lab["results"]) == ("result_ready", None)
    _run(_exec(tenant, "UPDATE lab_orders SET status = 'verified' WHERE id = :i", i=order_id))
    [lab] = _do(tenant, api.opinion_case, opinion.id, sp)["lab_orders"]
    assert lab["results"] == {"TROP": "0.4"}


def test_a_waiting_patient_shows_as_back_once_the_opinion_is_signed(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    visit_id = _visit(tenant, gp_id)
    opinion = _ask(tenant, visit_id, gp, to=sp_id)
    _run(_exec(tenant, "UPDATE visits SET sent_for_test_at = :t WHERE id = :v", v=visit_id,
               t=datetime.now(timezone.utc) - timedelta(minutes=5)))

    async def wait(s):
        return (await visit_test_wait.waits_for_visits(s, [await s.get(Visit, visit_id)]))[visit_id]

    before = _call(tenant, wait)
    assert (before["tests"], before["back"]) == ([{"name": "Opinion from Dr. Heart One", "done": False}], False)
    _do(tenant, api.sign_opinion, opinion.id, sp, SIGN)
    assert _call(tenant, wait)["back"] is True


# ── concurrency (PostgreSQL) ─────────────────────────────────────────────────

def _race(schema, *calls):
    async def go():
        engine = _engine(schema)
        maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        async def one(call):
            async with maker() as s:
                return await call(s)
        try:
            return await asyncio.gather(*(one(c) for c in calls), return_exceptions=True)
        finally:
            await engine.dispose()
    return _run(go())


def _one_wins(results, *statuses):
    errors = [r for r in results if isinstance(r, Exception)]
    assert len(errors) == len(results) - 1, results
    assert all(isinstance(e, HTTPException) and e.status_code in statuses for e in errors), errors


def test_two_doctors_of_the_department_cannot_both_take_a_request(tenant, pair):
    gp_id, gp = pair["gp"]
    _, first = pair["specialist"]
    _, second = _doctor(tenant, "Heart Two", department=pair["department"])
    opinion = _ask(tenant, _visit(tenant, gp_id), gp, department=pair["department"])
    assert opinion.to_doctor_id is None
    for user in (first, second):
        assert opinion.id in [o.id for o in _call(tenant, lambda s: api.incoming_requests(session=s, current_user=user))]
    _one_wins(_race(tenant, *(lambda s, u=u: api.sign_opinion(opinion.id, SIGN, session=s, current_user=u)
                              for u in (first, second))), 403)


def test_two_receptionists_bill_once(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    facility, visit_id = _facility(tenant), _visit(tenant, gp_id)
    opinion = _ask(tenant, visit_id, gp, to=sp_id)
    _do(tenant, api.sign_opinion, opinion.id, sp, SIGN)
    _run(_exec(tenant, "UPDATE specialist_opinions SET fee = 150, billing_status = 'UNBILLED' WHERE id = :i", i=opinion.id))
    _one_wins(_race(tenant, *(lambda s: api.bill_opinion(
        opinion.id, session=s, current_user=_user(tenant, "receptionist"), facility_id=facility) for _ in range(3))), 409)
    assert len(_lines(tenant, visit_id)) == 1


def test_a_request_never_slips_in_while_the_visit_closes(tenant, pair):
    (gp_id, gp), (sp_id, _) = pair["gp"], pair["specialist"]
    visit_id, closing = _visit(tenant, gp_id), _in_facility(tenant, gp)
    _run(_exec(tenant, "UPDATE consultations SET status = 'completed' WHERE visit_id = :v", v=visit_id))

    async def close(s):
        await complete_consultation(s, visit_id, closing)
        await s.commit()

    _one_wins(_race(tenant, close, lambda s: api.request_opinion(OpinionCreate(
        visit_id=visit_id, to_doctor_id=sp_id, question="Last minute"), session=s, current_user=gp)), 409)


def test_the_audit_trail_has_no_clinical_text(tenant, pair):
    (gp_id, gp), (sp_id, sp) = pair["gp"], pair["specialist"]
    opinion = _ask(tenant, _visit(tenant, gp_id), gp, to=sp_id)
    _do(tenant, api.sign_opinion, opinion.id, sp, SIGN)
    rows = _run(_fetch(tenant, "SELECT action, new_value::text AS v FROM audit_logs WHERE resource_id = :i"
                               " ORDER BY timestamp", i=str(opinion.id)))
    assert [r["action"] for r in rows] == ["CREATE", "UPDATE"]
    assert not any(t in r["v"] for r in rows for t in ("No acute", "Aspirin", "ischaemic"))


def test_migration_is_reversible():
    schema = f"a64m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0127")
        assert _run(_fetch(schema, "SELECT to_regclass('specialist_opinions') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
