"""A-21: UHID series and Aadhaar encryption (tenant schemas only).

- ``uhid_seq``: the per-hospital UHID number sequence. It starts at 1; a hospital continuing another system's
  series sets the next number in UHID settings.
- ``patients.legacy_uhid`` (+ index): the previous system's number, for search.
- Aadhaar: ``aadhaar_encrypted`` (AES-256-GCM), ``aadhaar_hash`` (keyed HMAC, for exact matching) and
  ``aadhaar_last4`` (display/search). Existing ``aadhar_number`` values are encrypted into the new columns and the
  plaintext column is dropped. This needs the integration master key; with Aadhaar rows present and no key the
  upgrade stops before changing anything.

Downgrade decrypts back into ``aadhar_number`` (the same key is needed) and drops the new columns and sequence.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0114"
down_revision = "0113"
branch_labels = None
depends_on = None


def _schema(bind) -> str:
    return bind.execute(sa.text("SELECT current_schema()")).scalar()


def _columns(bind, schema: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns("patients", schema=schema)}


def upgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    if schema == "public" or not sa.inspect(bind).has_table("patients", schema=schema):
        return
    if "aadhaar_hash" in _columns(bind, schema):
        return
    from app.core import pii_crypto

    rows = []
    if "aadhar_number" in _columns(bind, schema):
        rows = bind.execute(sa.text(
            "SELECT id, aadhar_number FROM patients WHERE NULLIF(TRIM(aadhar_number), '') IS NOT NULL")).all()
    if rows:
        pii_crypto.reset_key_cache()
        pii_crypto.lookup_hash("0")     # fails here, before any DDL, when the key is not configured

    op.execute("CREATE SEQUENCE IF NOT EXISTS uhid_seq START WITH 1")
    op.add_column("patients", sa.Column("aadhaar_encrypted", sa.Text()))
    op.add_column("patients", sa.Column("aadhaar_hash", sa.String(64)))
    op.add_column("patients", sa.Column("aadhaar_last4", sa.String(4)))
    op.add_column("patients", sa.Column("legacy_uhid", sa.String(30)))
    op.create_index("ix_patients_aadhaar_hash", "patients", ["aadhaar_hash"])
    op.create_index("ix_patients_aadhaar_last4", "patients", ["aadhaar_last4"])
    op.create_index("ix_patients_legacy_uhid", "patients", ["legacy_uhid"])

    update = sa.text("UPDATE patients SET aadhaar_encrypted = :enc, aadhaar_hash = :h, aadhaar_last4 = :l4"
                     " WHERE id = :id")
    for patient_id, number in rows:
        digits = pii_crypto.normalise(number)
        if not digits:
            continue
        bind.execute(update, {"id": patient_id, "enc": pii_crypto.encrypt(digits),
                              "h": pii_crypto.lookup_hash(digits), "l4": pii_crypto.last4(digits)})
    if "aadhar_number" in _columns(bind, schema):
        op.drop_column("patients", "aadhar_number")


def downgrade() -> None:
    bind = op.get_bind()
    schema = _schema(bind)
    if schema == "public" or "aadhaar_hash" not in _columns(bind, schema):
        return
    from app.core import pii_crypto

    rows = bind.execute(sa.text("SELECT id, aadhaar_encrypted FROM patients WHERE aadhaar_encrypted IS NOT NULL")).all()
    if rows:
        pii_crypto.reset_key_cache()
        pii_crypto.lookup_hash("0")
    op.add_column("patients", sa.Column("aadhar_number", sa.String(12)))
    restore = sa.text("UPDATE patients SET aadhar_number = :n WHERE id = :id")
    for patient_id, token in rows:
        bind.execute(restore, {"id": patient_id, "n": pii_crypto.decrypt(token)[:12]})
    op.drop_index("ix_patients_legacy_uhid", table_name="patients")
    op.drop_index("ix_patients_aadhaar_last4", table_name="patients")
    op.drop_index("ix_patients_aadhaar_hash", table_name="patients")
    for column in ("legacy_uhid", "aadhaar_last4", "aadhaar_hash", "aadhaar_encrypted"):
        op.drop_column("patients", column)
    op.execute("DROP SEQUENCE IF EXISTS uhid_seq")
