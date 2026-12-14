"""A-48: DPDP privacy notice and consent record (PostgreSQL).

* registration records consent for every purpose against the current notice version (audited); an outdated
  version is refused and the patient is not saved;
* a new notice version asks again (``needs_consent``) until consent is recorded for it;
* withdrawing messaging consent stops reminders and the welcome message at send time, but not the booking
  confirmation the hospital must send; a patient with no record yet is not blocked;
* withdrawal is audited, needs an active consent, and is limited to reception and hospital admin;
* the public API shows the current notice and records consent only for the signed-in patient's own records;
* migration 0119 downgrades and re-applies.
"""
import uuid
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.public.v1.privacy import give_consent, my_consents, public_privacy_notice
from app.api.v1.patients import register_patient
from app.api.v1.privacy import capture_consent, get_consents, publish_notice, withdraw_consent
from app.core.dependencies import require_role
from app.schemas.consent import ConsentCapture, ConsentWithdraw, PrivacyNoticeCreate, PublicConsentCapture
from app.schemas.patient import PatientCreate
from app.services import consent
from app.services.notification_delivery import CONSENT_SKIPPED, NotificationDelivery
from app.services.notifications import TemplateKey, send_notification
from app.services.tenant_provisioning import run_tenant_migrations_sync
from app.worker.outbox_consumer import OutboxMessage
from tests.test_facilities_a06 import _alembic, _drop, _engine, _fetch, _register, _run
from tests.test_notifications_a05 import FakeMSG91, _templates
from tests.test_walkins_a09 import _with_session

NOTICE = "We use your health information to treat you, to send messages about your visits, and for research."


@pytest.fixture(scope="module")
def tenant():
    schema = f"a48_{uuid.uuid4().hex[:8]}"
    tenant_id = _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield {"schema": schema, "tenant_id": tenant_id}
    finally:
        _run(_drop(schema))


@pytest.fixture(autouse=True)
def _no_welcome_lookup(monkeypatch):
    from app.api.v1 import patients as patients_api

    async def _ctx(*_a, **_k):
        return "A48 Hospital", timezone.utc
    monkeypatch.setattr(patients_api, "hospital_context", _ctx)


def _user(t, role="receptionist"):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": t["schema"], "tenant_id": str(t["tenant_id"])}


def _call(t, fn):
    return _run(_with_session(t["schema"], fn))


def _publish(t, text=NOTICE, **kw):
    return _call(t, lambda s: publish_notice(PrivacyNoticeCreate(text_en=text, **kw), session=s,
                                             current_user=_user(t, "hospital_admin")))


def _register_patient(t, consent_payload=None, phone=None):
    payload = PatientCreate(first_name="Asha", last_name="Test", gender="female",
                            phone=phone or f"9{uuid.uuid4().int % 10**9:09d}", consent=consent_payload)
    return _call(t, lambda s: register_patient(payload, session=s, current_user=_user(t)))


def _answers(version, *, treatment=True, messaging=True, research=False):
    return ConsentCapture(notice_version=version, purposes={"treatment": treatment, "messaging": messaging,
                                                            "research": research})


def test_registration_records_consent_with_the_current_notice_version(tenant):
    notice = _publish(tenant, local_language="kn", text_local="ನಿಮ್ಮ ಆರೋಗ್ಯ ಮಾಹಿತಿಯನ್ನು ನಾವು ಚಿಕಿತ್ಸೆಗಾಗಿ ಬಳಸುತ್ತೇವೆ.")
    patient = _register_patient(tenant, _answers(notice.version, research=False))
    rows = _run(_fetch(tenant["schema"], "SELECT purpose, granted, notice_version, channel, captured_by"
                                         " FROM patient_consents WHERE patient_id = :p ORDER BY purpose", p=patient.id))
    assert [(r["purpose"], r["granted"], r["notice_version"], r["channel"]) for r in rows] == [
        ("messaging", True, notice.version, "reception"), ("research", False, notice.version, "reception"),
        ("treatment", True, notice.version, "reception")]
    assert all(r["captured_by"] is not None for r in rows)
    status = _call(tenant, lambda s: get_consents(patient.id, session=s, _=_user(tenant)))
    assert status["needs_consent"] is False and status["purposes"]["research"]["active"] is False
    [audit] = _run(_fetch(tenant["schema"], "SELECT new_value FROM audit_logs WHERE action = 'CONSENT_RECORDED'"
                                            " AND patient_id = :p", p=patient.id))
    assert audit["new_value"]["purposes"] == {"treatment": True, "messaging": True, "research": False}

    # an outdated notice version is refused and the patient is not saved
    phone = f"8{uuid.uuid4().int % 10**9:09d}"
    with pytest.raises(HTTPException) as exc:
        _register_patient(tenant, _answers(notice.version - 1 if notice.version > 1 else notice.version + 5), phone)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "PRIVACY_NOTICE_OUTDATED"
    assert _run(_fetch(tenant["schema"], "SELECT id FROM patients WHERE phone = :p", p=phone)) == []
    with pytest.raises(ValidationError):
        ConsentCapture(notice_version=1, purposes={"treatment": True, "messaging": True})


def test_a_new_notice_version_asks_again(tenant):
    first = _publish(tenant)
    patient = _register_patient(tenant, _answers(first.version))
    second = _publish(tenant, text=NOTICE + " We now also share data with your insurer when you ask us to.")
    assert second.version == first.version + 1
    status = _call(tenant, lambda s: get_consents(patient.id, session=s, _=_user(tenant)))
    assert status["needs_consent"] is True and status["current_notice_version"] == second.version
    assert status["purposes"]["messaging"]["notice_version"] == first.version   # the earlier answer stays visible

    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: capture_consent(patient.id, _answers(first.version), session=s,
                                                current_user=_user(tenant)))
    assert exc.value.status_code == 422
    status = _call(tenant, lambda s: capture_consent(patient.id, _answers(second.version, messaging=False),
                                                     session=s, current_user=_user(tenant)))
    assert status["needs_consent"] is False and status["purposes"]["messaging"]["active"] is False
    notices = _run(_fetch(tenant["schema"], "SELECT version, text_en FROM privacy_notices ORDER BY version"))
    assert notices[-2]["text_en"] == NOTICE                                   # earlier versions are kept unchanged


def test_withdrawal_is_audited_and_limited(tenant):
    notice = _publish(tenant)
    patient = _register_patient(tenant, _answers(notice.version, research=True))
    status = _call(tenant, lambda s: withdraw_consent(patient.id, "research", ConsentWithdraw(reason="Changed mind"),
                                                      session=s, current_user=_user(tenant)))
    assert status["purposes"]["research"]["active"] is False
    assert status["purposes"]["research"]["withdraw_reason"] == "Changed mind"
    with pytest.raises(HTTPException) as exc:                                 # nothing active left to withdraw
        _call(tenant, lambda s: withdraw_consent(patient.id, "research", ConsentWithdraw(), session=s,
                                                 current_user=_user(tenant)))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: withdraw_consent(patient.id, "marketing", ConsentWithdraw(), session=s,
                                                 current_user=_user(tenant)))
    assert exc.value.status_code == 404
    [audit] = _run(_fetch(tenant["schema"], "SELECT reason, role FROM audit_logs WHERE action = 'CONSENT_WITHDRAWN'"
                                            " AND patient_id = :p", p=patient.id))
    assert audit == {"reason": "Changed mind", "role": "receptionist"}

    check = require_role("receptionist", "hospital_admin")
    for role in ("doctor", "nurse", "pharmacist"):
        with pytest.raises(HTTPException) as exc:
            _run(check({"sub": str(uuid.uuid4()), "role": role}))
        assert exc.value.status_code == 403


def _deliver(t, notification_id):
    async def go():
        engine = _engine(t["schema"])
        fake = FakeMSG91()

        async def resolve(_schema, _channel):
            return fake
        try:
            delivery = NotificationDelivery(session_factory=async_sessionmaker(engine, expire_on_commit=False,
                                                                               class_=AsyncSession),
                                            resolve_client=resolve)
            await delivery.handle_requested(OutboxMessage(
                id=uuid.uuid4(), tenant_schema=t["schema"], event_type="notification.requested",
                aggregate_type="notification", aggregate_id=notification_id,
                payload={"notification_id": str(notification_id)}, attempts=1, created_at=datetime.now(timezone.utc)))
        finally:
            await engine.dispose()
        return fake
    return _run(go())


def test_withdrawn_messaging_consent_stops_reminders_but_not_booking_messages(tenant):
    variables = {"patient_name": "Asha", "hospital_name": "A48", "appointment_date": "15 Dec",
                 "appointment_time": "10:00", "doctor_name": "Dr X"}

    async def add_templates(s):
        s.add_all(_templates(key=TemplateKey.APPT_REMINDER, buttons=()) + _templates(key=TemplateKey.APPT_CONFIRMED,
                                                                                    buttons=()))
        await s.commit()
    _call(tenant, add_templates)

    notice = _publish(tenant)
    patient = _register_patient(tenant, _answers(notice.version))

    async def queue(s, key):
        n = send_notification(s, patient, key, variables)
        await s.commit()
        return n.id

    def status_of(nid):
        return _run(_fetch(tenant["schema"], "SELECT status, error FROM notifications WHERE id = :n", n=nid))[0]

    reminder_before = _call(tenant, lambda s: queue(s, TemplateKey.APPT_REMINDER))
    assert len(_deliver(tenant, reminder_before).whatsapp_calls) == 1     # consent given: sent
    assert status_of(reminder_before)["status"] == "sent"

    reminder = _call(tenant, lambda s: queue(s, TemplateKey.APPT_REMINDER))   # queued before the withdrawal
    _call(tenant, lambda s: withdraw_consent(patient.id, "messaging", ConsentWithdraw(reason="No reminders"),
                                             session=s, current_user=_user(tenant)))
    confirmation = _call(tenant, lambda s: queue(s, TemplateKey.APPT_CONFIRMED))

    fake = _deliver(tenant, reminder)
    assert fake.whatsapp_calls == [] and fake.sms_calls == []
    assert status_of(reminder) == {"status": "failed", "error": CONSENT_SKIPPED}
    assert len(_deliver(tenant, confirmation).whatsapp_calls) == 1       # booking messages are always sent
    assert status_of(confirmation)["status"] == "sent"

    # a patient registered before A-48 (no record) still gets reminders; the screen asks at the next visit
    legacy = _register_patient(tenant)

    async def allowed(s):
        return await consent.messaging_allowed(s, legacy.id, TemplateKey.APPT_REMINDER)
    assert _call(tenant, allowed) is True
    assert _call(tenant, lambda s: get_consents(legacy.id, session=s, _=_user(tenant)))["needs_consent"] is True


def test_public_api_shows_the_notice_and_records_only_own_consent(tenant):
    notice = _publish(tenant)
    mine, other = _register_patient(tenant), _register_patient(tenant)
    token = {"sub": str(uuid.uuid4()), "tenant_id": str(tenant["tenant_id"]), "patient_ids": [str(mine.id)]}

    shown = _call(tenant, lambda s: public_privacy_notice(session=s))
    assert shown.version == notice.version and shown.text_en == NOTICE
    body = PublicConsentCapture(patient_id=mine.id, notice_version=notice.version,
                                purposes={"treatment": True, "messaging": False, "research": False})
    status = _call(tenant, lambda s: give_consent(body, payload=token, session=s))
    assert status["needs_consent"] is False and status["purposes"]["messaging"]["channel"] == "public"
    rows = _run(_fetch(tenant["schema"], "SELECT DISTINCT captured_by FROM patient_consents WHERE patient_id = :p",
                       p=mine.id))
    assert rows == [{"captured_by": None}]
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: give_consent(body.model_copy(update={"patient_id": other.id}), payload=token,
                                             session=s))
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: my_consents(other.id, payload=token, session=s))
    assert exc.value.status_code == 404


def test_publishing_needs_both_local_fields_or_neither(tenant):
    with pytest.raises(HTTPException) as exc:
        _publish(tenant, local_language="kn")
    assert exc.value.status_code == 422
    with pytest.raises(ValidationError):
        PrivacyNoticeCreate(text_en="too short")


def test_migration_is_reversible():
    schema = f"a48m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        assert _run(_fetch(schema, "SELECT to_regclass('patient_consents') IS NOT NULL AS t")) == [{"t": True}]
        _alembic(schema, "downgrade", "0118")
        assert _run(_fetch(schema, "SELECT to_regclass('patient_consents') AS a, to_regclass('privacy_notices') AS b")) \
            == [{"a": None, "b": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
