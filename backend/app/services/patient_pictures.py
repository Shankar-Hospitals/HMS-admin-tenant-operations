"""A-59: reading uploaded pictures and matching them to a diagnosis."""
from __future__ import annotations

import re
from io import BytesIO
from typing import Iterable

from PIL import Image, ImageOps

from app.models.tenant.patient_picture import PatientPicture
from app.services.document_storage import LocalFileDocumentStorage

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_SOURCE_PIXELS = 40_000_000
MAX_SIDE = 1920   # the patient display is at most this wide
FORMATS = ("PNG", "JPEG", "WEBP")
_ICD10 = re.compile(r"^[A-Z][0-9][0-9A-Z][0-9A-Z]{0,4}$")

picture_storage = LocalFileDocumentStorage(subroot="patient-pictures")


class PictureError(ValueError):
    pass


def normalise_code(code: str) -> str:
    return code.strip().upper().replace(".", "")


def parse_codes(text: str) -> list[str]:
    """"M17, k80.2" → ["M17", "K802"]."""
    codes = list(dict.fromkeys(normalise_code(c) for c in text.split(",") if c.strip()))
    bad = [c for c in codes if not _ICD10.match(c)]
    if bad:
        raise PictureError(f"Not an ICD-10 code: {', '.join(bad)}")
    if not codes:
        raise PictureError("Enter at least one ICD-10 code")
    return codes


def prepare_image(data: bytes) -> bytes:
    """Re-encode as a PNG that fits the display.

    Re-encoding drops everything hidden in the file, such as a photo's location or a patient's name.
    """
    if len(data) > MAX_UPLOAD_BYTES:
        raise PictureError("The picture must be smaller than 8 MB")
    try:
        with Image.open(BytesIO(data), formats=FORMATS) as image:
            if image.width * image.height > MAX_SOURCE_PIXELS:
                raise PictureError("The picture has too many pixels")
            clean = ImageOps.exif_transpose(image).convert("RGBA")
    except PictureError:
        raise
    except Exception as exc:
        raise PictureError("Upload a PNG, JPEG or WEBP picture") from exc
    clean.thumbnail((MAX_SIDE, MAX_SIDE))
    flat = Image.new("RGB", clean.size, "white")
    flat.paste(clean, mask=clean.getchannel("A"))
    out = BytesIO()
    flat.save(out, "PNG")
    return out.getvalue()


def match(pictures: Iterable[PatientPicture], codes: Iterable[str]) -> list[PatientPicture]:
    """Pictures for these diagnosis codes, the most specific link first."""
    wanted = [normalise_code(c) for c in codes]
    scored = []
    for picture in pictures:
        score = max((len(link) for link in picture.icd10_codes for code in wanted if code.startswith(link)), default=0)
        if score:
            scored.append((-score, picture.title, picture))
    return [picture for *_, picture in sorted(scored, key=lambda row: row[:2])]
