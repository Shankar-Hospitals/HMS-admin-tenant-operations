"""A-59: approved picture library for the patient screen (PostgreSQL)."""
import uuid
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from PIL import Image

from app.api.v1 import patient_pictures as api
from app.core.uploads import PUBLIC_UPLOAD_SUBDIRS
from app.services import patient_pictures as svc
from app.services.document_storage import LocalFileDocumentStorage
from app.services.tenant_provisioning import run_tenant_migrations_sync
from tests.test_facilities_a06 import _alembic, _drop, _fetch, _register, _run
from tests.test_walkins_a09 import _with_session


def _image(fmt="PNG", size=(40, 30), mode="RGB", **save) -> bytes:
    out = BytesIO()
    Image.new(mode, size, (200, 30, 30) if mode == "RGB" else (200, 30, 30, 0)).save(out, fmt, **save)
    return out.getvalue()


def test_codes_are_normalised_and_checked():
    assert svc.parse_codes("M17, k80.2,m17") == ["M17", "K802"]
    for bad in ("knee", "M17, knee", "", " , "):
        with pytest.raises(svc.PictureError):
            svc.parse_codes(bad)


def test_the_most_specific_picture_comes_first_and_others_are_left_out():
    def picture(title, *codes):
        return SimpleNamespace(title=title, icd10_codes=list(codes))
    knee, right_knee, stone = picture("Knee", "M17"), picture("Right knee", "M1711"), picture("Gallstone", "K80")
    assert svc.match([knee, right_knee, stone], ["M17.11"]) == [right_knee, knee]
    assert svc.match([knee, right_knee, stone], ["m17.9"]) == [knee]
    assert svc.match([knee, right_knee, stone], ["M1", "Z00.0"]) == []


def test_pictures_are_re_encoded_without_hidden_data():
    exif = Image.Exif()
    exif[0x010E] = "PATIENT NAME"
    original = _image("JPEG", exif=exif)
    assert b"PATIENT NAME" in original
    clean = svc.prepare_image(original)
    assert clean.startswith(b"\x89PNG") and b"PATIENT NAME" not in clean
    assert Image.open(BytesIO(svc.prepare_image(_image(size=(4000, 1000))))).size == (1920, 480)
    assert Image.open(BytesIO(svc.prepare_image(_image(mode="RGBA")))).getpixel((0, 0)) == (255, 255, 255)


@pytest.mark.parametrize("data", [b"", b"<svg xmlns='http://www.w3.org/2000/svg'/>", b"%PDF-1.4", _image("GIF"),
                                  b"x" * (svc.MAX_UPLOAD_BYTES + 1)])
def test_other_files_are_refused(data):
    with pytest.raises(svc.PictureError):
        svc.prepare_image(data)


def test_picture_files_are_not_publicly_served():
    assert "patient-pictures" not in PUBLIC_UPLOAD_SUBDIRS


@pytest.fixture(scope="module")
def tenant():
    schema = f"a59_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop(schema))


def test_upload_approve_match_and_retire(tenant, tmp_path, monkeypatch):
    storage = LocalFileDocumentStorage()
    storage._root = tmp_path
    monkeypatch.setattr(svc, "picture_storage", storage)
    doctor = {"sub": str(uuid.uuid4()), "role": "doctor", "tenant_schema": tenant}
    admin = {**doctor, "sub": str(uuid.uuid4()), "role": "hospital_admin"}

    def call(fn):
        return _run(_with_session(tenant, fn))

    def upload(codes="M17", data=None):
        return call(lambda s: api.upload_picture(
            title=" Knee arthritis ", icd10_codes=codes, source="Hospital", licence="Own work", credit=" ",
            file=UploadFile(BytesIO(data if data is not None else _image())), session=s, current_user=admin))

    def suggested():
        return [p.id for p in call(lambda s: api.list_pictures(status_filter=None, codes=["M17.1"], session=s, _=doctor))]

    picture = upload()
    assert (picture.status, picture.title, picture.credit) == ("PENDING", "Knee arthritis", None)
    assert suggested() == []   # never suggested before a doctor approves
    for bad in ({"codes": "knee"}, {"data": b"not a picture"}):
        with pytest.raises(HTTPException) as exc:
            upload(**bad)
        assert exc.value.status_code == 422

    approved = call(lambda s: api.approve_picture(picture.id, session=s, current_user=doctor))
    assert approved.status == "APPROVED" and str(approved.approved_by) == doctor["sub"] and approved.approved_at
    assert suggested() == [picture.id]
    image = call(lambda s: api.picture_image(picture.id, session=s, _=doctor))
    assert image.media_type == "image/png" and image.body.startswith(b"\x89PNG")

    call(lambda s: api.retire_picture(picture.id, session=s, current_user=admin))
    assert suggested() == []
    for again in (api.approve_picture, api.retire_picture):   # a retired picture cannot come back
        with pytest.raises(HTTPException) as exc:
            call(lambda s, f=again: f(picture.id, session=s, current_user=doctor))
        assert exc.value.status_code == 409
    audit = _run(_fetch(tenant, "SELECT action FROM audit_logs WHERE resource_type = 'patient_picture' ORDER BY timestamp"))
    assert [a["action"] for a in audit] == ["CREATE", "APPROVE", "RETIRE"]


def test_only_doctors_approve():
    def roles(path):
        route = next(r for r in api.router.routes if r.path == path)
        guard = next(d.call for d in route.dependant.dependencies if d.name in ("current_user", "_"))
        return set(next(c.cell_contents for c in guard.__closure__ if isinstance(c.cell_contents, tuple)))
    assert roles("/{picture_id}/approve") == {"doctor"}
    assert roles("/{picture_id}/image") == roles("/{picture_id}/retire") == {"doctor", "hospital_admin"}


def test_migration_is_reversible():
    schema = f"a59m_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        _alembic(schema, "upgrade", "head")
        _alembic(schema, "downgrade", "0123")
        assert _run(_fetch(schema, "SELECT to_regclass('patient_pictures') AS t")) == [{"t": None}]
        _alembic(schema, "upgrade", "head")
    finally:
        _run(_drop(schema))
