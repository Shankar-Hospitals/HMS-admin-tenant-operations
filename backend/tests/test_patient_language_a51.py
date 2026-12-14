"""A-51: prescription instructions in the patient's language (Kannada first)."""
import uuid
import zlib
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.patients import register_patient, update_patient
from app.api.v1.translations import (
    delete_translation, get_language_settings, list_translations, put_language_settings, upsert_translation,
)
from app.core.prescription_pdf_service import (
    build_prescription_pdf, canonical_prescription_snapshot, mixed_script_markup, translated_line, _language_font,
)
from app.schemas.patient import PatientCreate, PatientUpdate
from app.schemas.translation import LanguageSettingsUpdate, TranslationUpsert
from app.services import translations as svc
from app.services.consultation_completion import _document_snapshot, _translation
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session

MEDS = [
    {"medicine": "Paracetamol 650", "dose": "1 tab", "frequency": "1-0-1-0", "duration": "5 days", "route": "oral",
     "timing_relative_to_food": "After Food"},
    {"medicine": "Pantoprazole 40", "dose": "1 tab", "frequency": "OD", "duration": "2 weeks", "route": "oral",
     "timing_relative_to_food": "Before Food"},
    {"medicine": "Cetirizine", "dose": "1", "frequency": "QHS", "duration": "as needed", "route": "oral"},
]
WORDS = {
    ("frequency", "m"): "ಬೆಳಿಗ್ಗೆ", ("frequency", "e"): "ಸಂಜೆ", ("frequency", "od"): "ದಿನಕ್ಕೆ ಒಂದು ಬಾರಿ",
    ("timing", "after food"): "ಊಟದ ನಂತರ", ("timing", "before food"): "ಊಟದ ಮೊದಲು",
    ("route", "oral"): "ಬಾಯಿಯ ಮೂಲಕ", ("label", "days"): "ದಿನಗಳು", ("label", "weeks"): "ವಾರಗಳು",
    ("medicine", "paracetamol 650"): "ಪ್ಯಾರಸಿಟಮಾಲ್ 650",
}


# ── translation rules (no database) ───────────────────────────────────────────

def test_translations_fall_back_to_english_field_by_field():
    para, panto, cetirizine = svc.translate_medicines(MEDS, WORDS)
    assert para == {"medicine": "ಪ್ಯಾರಸಿಟಮಾಲ್ 650", "frequency": "ಬೆಳಿಗ್ಗೆ 1, ಸಂಜೆ 1", "timing": "ಊಟದ ನಂತರ",
                    "route": "ಬಾಯಿಯ ಮೂಲಕ", "duration": "5 ದಿನಗಳು"}
    assert panto["medicine"] is None and panto["frequency"] == "ದಿನಕ್ಕೆ ಒಂದು ಬಾರಿ" and panto["duration"] == "2 ವಾರಗಳು"
    # QHS has no translation and "as needed" is not a duration: both stay English (None)
    assert (cetirizine["frequency"], cetirizine["duration"], cetirizine["timing"]) == (None, None, None)
    # an M-A-E-N pattern with a slot that has no translation is not half-translated
    assert svc.translate_medicines([{"medicine": "X", "frequency": "1-1-0-0"}], WORDS)[0]["frequency"] is None
    # lookups ignore case and extra spaces
    assert svc.translate_medicines([{"medicine": "  PARACETAMOL   650 ", "route": "Oral"}], WORDS)[0]["route"] == "ಬಾಯಿಯ ಮೂಲಕ"
    assert translated_line("Cetirizine", cetirizine) == "Cetirizine: ಬಾಯಿಯ ಮೂಲಕ"
    assert translated_line("X", {"medicine": "ಎಕ್ಸ್"}) is None  # a name alone adds nothing


def test_language_codes():
    assert svc.normalise_language(None) is None and svc.normalise_language(" EN ") is None
    assert svc.normalise_language("KN") == "kn"
    with pytest.raises(ValueError):
        svc.normalise_language("xx")
    with pytest.raises(ValidationError):
        PatientCreate(first_name="A", last_name="B", gender="other", phone="9000000051", preferred_language="fr")
    assert PatientCreate(first_name="A", last_name="B", gender="other", phone="9000000051",
                         preferred_language="kn").preferred_language == "kn"


def _snapshot(translation=None):
    return canonical_prescription_snapshot({
        "id": uuid.UUID(int=1), "visit_id": uuid.UUID(int=2), "uhid": "A51-1", "status": "finalized",
        "medicines": MEDS, "patient_name": "Test Patient", "doctor_name": "Dr Test",
        "created_at": datetime(2026, 12, 14, tzinfo=timezone.utc), "translation": translation,
    })



def test_pdf_in_english_and_bilingual():
    english = _snapshot()
    assert "translation" not in english   # English snapshots keep their earlier shape and checksum
    english_pdf = build_prescription_pdf(english)
    assert english_pdf.startswith(b"%PDF") and b"NotoSansKannada" not in english_pdf

    section = {"language": "kn", "language_name": "ಕನ್ನಡ", "heading": "ಔಷಧಿ ತೆಗೆದುಕೊಳ್ಳುವ ವಿಧಾನ",
               "medicines": svc.translate_medicines(MEDS, WORDS)}
    bilingual = _snapshot(section)
    assert bilingual["translation"] == section
    bilingual_pdf = build_prescription_pdf(bilingual)
    assert bilingual_pdf.startswith(b"%PDF") and b"NotoSansKannada" in bilingual_pdf
    assert len(bilingual_pdf) > len(english_pdf)


def test_text_the_language_font_lacks_falls_back_to_helvetica():
    font = _language_font("kn")
    assert font is not None
    markup = mixed_script_markup("Cetirizine: ಬಾಯಿಯ ಮೂಲಕ · 5 ದಿನಗಳು", font)
    assert markup == ('<font name="Helvetica">Cetirizine</font>: ಬಾಯಿಯ ಮೂಲಕ <font name="Helvetica">·</font>'
                      ' 5 ದಿನಗಳು')
    assert "<b>" not in mixed_script_markup("A & <b>", font)   # text is escaped, never markup


# ── settings, translations and the patient's language (PostgreSQL) ────────────

@pytest.fixture(scope="module")
def tenant():
    schema = f"a51_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


def _user(schema, role="hospital_admin"):
    return {"sub": str(uuid.uuid4()), "role": role, "tenant_schema": schema, "timezone": "Asia/Kolkata"}


def _call(schema, fn):
    return _run(_with_session(schema, fn))


def test_admin_sets_the_second_language_and_maintains_translations(tenant):
    admin = _user(tenant)
    assert _call(tenant, lambda s: get_language_settings(session=s, current_user=_user(tenant, "receptionist"))) == {
        "second_language": None, "supported": [{"code": "kn", "name": "Kannada", "native_name": "ಕನ್ನಡ"}]}
    with pytest.raises(HTTPException) as exc:   # nothing to list before a language is chosen
        _call(tenant, lambda s: list_translations(language=None, session=s, current_user=admin))
    assert exc.value.status_code == 409
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: put_language_settings(LanguageSettingsUpdate(second_language="ta"), session=s,
                                                      current_user=admin))
    assert exc.value.status_code == 422

    _call(tenant, lambda s: put_language_settings(LanguageSettingsUpdate(second_language="kn"), session=s,
                                                  current_user=admin))
    row = _call(tenant, lambda s: upsert_translation(TranslationUpsert(language="kn", kind="timing",
                                                                       source_key="  After   FOOD ", text="ಊಟದ ಮುಂಚೆ"),
                                                     session=s, current_user=admin))
    again = _call(tenant, lambda s: upsert_translation(TranslationUpsert(language="kn", kind="timing",
                                                                         source_key="after food", text="ಊಟದ ನಂತರ"),
                                                       session=s, current_user=admin))
    assert again.id == row.id and again.source_key == "after food" and again.text == "ಊಟದ ನಂತರ"
    with pytest.raises(HTTPException) as exc:
        _call(tenant, lambda s: upsert_translation(TranslationUpsert(language="en", kind="route", source_key="oral",
                                                                     text="Oral"), session=s, current_user=admin))
    assert exc.value.status_code == 422

    catalogue = _call(tenant, lambda s: list_translations(language=None, session=s, current_user=admin))
    assert catalogue["language"] == "kn"
    assert [t.source_key for t in catalogue["translations"]] == ["after food"]
    assert "after food" not in catalogue["missing"]["timing"] and "before food" in catalogue["missing"]["timing"]
    assert "oral" in catalogue["missing"]["route"]
    audit = _run(_fetch(tenant, "SELECT action FROM audit_logs WHERE resource_type IN"
                                " ('display_translation', 'hospital_setting') ORDER BY timestamp"))
    assert [a["action"] for a in audit] == ["UPDATE", "UPSERT", "UPSERT"]

    _call(tenant, lambda s: delete_translation(row.id, session=s, current_user=admin))
    assert _run(_fetch(tenant, "SELECT count(*) AS n FROM display_translations"))[0]["n"] == 0


def test_patient_language_is_set_at_registration_and_drives_the_snapshot(tenant):
    admin, desk = _user(tenant), _user(tenant, "receptionist")
    _call(tenant, lambda s: put_language_settings(LanguageSettingsUpdate(second_language="kn"), session=s,
                                                  current_user=admin))
    for (kind, key), text in WORDS.items():
        _call(tenant, lambda s, k=kind, sk=key, t=text: upsert_translation(
            TranslationUpsert(language="kn", kind=k, source_key=sk, text=t), session=s, current_user=admin))

    created = _call(tenant, lambda s: register_patient(PatientCreate(
        first_name="Test", last_name="Language", gender="other", phone="9000000052", preferred_language="kn"),
        session=s, current_user=desk))
    assert created.preferred_language == "kn"
    english = _call(tenant, lambda s: register_patient(PatientCreate(
        first_name="Test", last_name="English", gender="other", phone="9000000053", override_duplicate=True),
        session=s, current_user=desk))
    assert english.preferred_language is None

    items = [SimpleNamespace(**{k: m.get(k) for k in ("medicine", "frequency", "route", "duration",
                                                      "timing_relative_to_food")}) for m in MEDS]
    prescription = SimpleNamespace(items=items)

    section = _call(tenant, lambda s: _translation(s, prescription, created))
    assert section["language"] == "kn" and section["language_name"] == "ಕನ್ನಡ" and section["heading"] is None
    assert section["medicines"][0]["frequency"] == "ಬೆಳಿಗ್ಗೆ 1, ಸಂಜೆ 1"
    assert _call(tenant, lambda s: _translation(s, prescription, english)) is None

    # the language is editable later; English again means no translation section
    updated = _call(tenant, lambda s: update_patient(created.id, PatientUpdate(preferred_language="en"), session=s,
                                                     current_user=desk))
    assert updated.preferred_language is None
    assert _call(tenant, lambda s: _translation(s, prescription, updated)) is None

    # the hospital turning the second language off stops it too
    _call(tenant, lambda s: put_language_settings(LanguageSettingsUpdate(second_language=None), session=s,
                                                  current_user=admin))
    reader = SimpleNamespace(preferred_language="kn")
    assert _call(tenant, lambda s: _translation(s, prescription, reader)) is None


def test_document_snapshot_carries_the_translation_only_when_given():
    rx = SimpleNamespace(id=uuid.uuid4(), uhid="A51-2", status="finalized", instructions=None, created_at=None,
                         doctor_id=None, version=1, items=[])
    visit = SimpleNamespace(id=uuid.uuid4())
    assert "translation" not in _document_snapshot(rx, visit, None, None)
    section = {"language": "kn", "language_name": "ಕನ್ನಡ", "heading": None, "medicines": []}
    assert _document_snapshot(rx, visit, None, None, translation=section)["translation"] == section


def test_migration_is_reversible():
    schema = f"a51m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0121")
        assert _run(_fetch(schema, "SELECT to_regclass('display_translations') AS t")) == [{"t": None}]
        cols = _run(_fetch(schema, "SELECT column_name FROM information_schema.columns WHERE table_schema = :s"
                                   " AND table_name = 'patients' AND column_name = 'preferred_language'", s=schema))
        assert cols == []
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
