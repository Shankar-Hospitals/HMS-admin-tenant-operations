"""
A-02 — Startup DDL moved into Alembic (real PostgreSQL).

Before A-02, `backend/entrypoint.sh` ran `app.scripts.ensure_schema` and the app
ran `init_db()` at startup; both changed the schema outside Alembic. This module
keeps a frozen copy of what `ensure_schema.py` enforced (generated from it before
it was deleted) and checks that `alembic upgrade head` alone already produces it.

Acceptance criteria:
  * Fresh database: `alembic upgrade head` alone produces the same schema as
    before — applying the legacy startup DDL on top changes nothing.
  * An existing database (pre-0097, rows missing `uhid`) upgrades without error;
    the upgrade is idempotent.
  * Startup no longer runs DDL (`init_db()`), and the entrypoint no longer runs
    `ensure_schema`.
"""
import asyncio
import importlib.util
import uuid
from pathlib import Path

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import settings
from app.services.tenant_provisioning import run_tenant_migrations_sync

PG_URL = settings.DATABASE_URL
BACKEND_DIR = Path(__file__).resolve().parents[1]

# ── Frozen copy of app/scripts/ensure_schema.py (removed in A-02) ────────────
LEGACY_TENANT_COLUMNS = [
    ('appointments', 'uhid', 'VARCHAR(20)'),
    ('appointments', 'type', "VARCHAR(20) NOT NULL DEFAULT 'walkin'"),
    ('appointments', 'booked_by_user_id', 'UUID'),
    ('visits', 'uhid', 'VARCHAR(20)'),
    ('visits', 'department_id', 'UUID'),
    ('queue_tokens', 'uhid', 'VARCHAR(20)'),
    ('queue_tokens', 'department_id', 'UUID'),
    ('queue_tokens', 'doctor_id', 'UUID'),
    ('queue_tokens', 'visit_id', 'UUID'),
    ('queue_tokens', 'notes', 'TEXT'),
    ('queue_tokens', 'cancelled_at', 'TIMESTAMP WITH TIME ZONE'),
    ('consultations', 'uhid', 'VARCHAR(20)'),
    ('vitals', 'uhid', 'VARCHAR(20)'),
    ('vitals', 'bmi', 'NUMERIC(5,2)'),
    ('prescriptions', 'uhid', 'VARCHAR(20)'),
    ('lab_orders', 'uhid', 'VARCHAR(20)'),
    ('lab_orders', 'status', "VARCHAR(20) NOT NULL DEFAULT 'ordered'"),
    ('lab_orders', 'ordered_at', 'TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()'),
    ('lab_orders', 'sample_collected_at', 'TIMESTAMP WITH TIME ZONE'),
    ('lab_orders', 'processing_started_at', 'TIMESTAMP WITH TIME ZONE'),
    ('lab_orders', 'result_ready_at', 'TIMESTAMP WITH TIME ZONE'),
    ('lab_orders', 'verified_at', 'TIMESTAMP WITH TIME ZONE'),
    ('lab_orders', 'completed_at', 'TIMESTAMP WITH TIME ZONE'),
    ('lab_results', 'uhid', 'VARCHAR(20)'),
    ('lab_results', 'notes', 'TEXT'),
    ('lab_results', 'critical_flags', 'JSONB'),
    ('lab_results', 'report_url', 'TEXT'),
    ('lab_results', 'reported_by_user_id', 'UUID'),
    ('lab_results', 'reported_at', 'TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()'),
    ('lab_results', 'verified_by_user_id', 'UUID'),
    ('lab_results', 'verified_at', 'TIMESTAMP WITH TIME ZONE'),
    ('audit_logs', 'tenant_schema', 'VARCHAR(100)'),
    ('audit_logs', 'role', 'VARCHAR(50)'),
    ('audit_logs', 'patient_id', 'UUID'),
    ('audit_logs', 'visit_id', 'UUID'),
    ('audit_logs', 'request_id', 'VARCHAR(100)'),
    ('audit_logs', 'source_ip', 'VARCHAR(45)'),
    ('audit_logs', 'reason', 'TEXT'),
    ('audit_logs', 'request_metadata', 'JSONB'),
    ('pharmacy_queue', 'uhid', 'VARCHAR(20)'),
    ('pharmacy_queue', 'notes', 'TEXT'),
    ('pharmacy_queue', 'updated_at', 'TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()'),
    ('pharmacy_queue', 'called_at', 'TIMESTAMP WITH TIME ZONE'),
    ('pharmacy_queue', 'dispensing_started_at', 'TIMESTAMP WITH TIME ZONE'),
    ('pharmacy_queue', 'dispensed_at', 'TIMESTAMP WITH TIME ZONE'),
    ('nurse_roster', 'department_id', 'UUID'),
    ('nurse_roster', 'substitute_user_id', 'UUID'),
    ('nurse_roster', 'substitution_reason', 'TEXT'),
    ('nurse_roster', 'is_active', 'BOOLEAN NOT NULL DEFAULT TRUE'),
    ('feedback', 'channel', "VARCHAR(20) NOT NULL DEFAULT 'staff'"),
    ('invoices', 'uhid', 'VARCHAR(20)'),
    ('invoices', 'razorpay_order_id', 'VARCHAR(120)'),
    ('invoices', 'razorpay_payment_id', 'VARCHAR(120)'),
    ('invoices', 'source', "VARCHAR(20) DEFAULT 'consultation'"),
    ('invoices', 'pharmacy_queue_id', 'UUID'),
    ('invoices', 'pharmacy_dispense_id', 'UUID'),
    ('invoices', 'paid_at', 'TIMESTAMP WITH TIME ZONE'),
    ('invoices', 'paid_amount', 'NUMERIC(10,2) NOT NULL DEFAULT 0'),
    ('invoices', 'receipt_number', 'VARCHAR(40)'),
    ('payments', 'invoice_id', 'UUID NOT NULL'),
    ('payments', 'amount', 'NUMERIC(10,2) NOT NULL'),
    ('payments', 'payment_method', "VARCHAR(20) NOT NULL DEFAULT 'cash'"),
    ('payments', 'status', "VARCHAR(20) NOT NULL DEFAULT 'captured'"),
    ('payments', 'transaction_reference', 'VARCHAR(120)'),
    ('payments', 'gateway', 'VARCHAR(30)'),
    ('payments', 'notes', 'TEXT'),
    ('payments', 'paid_at', 'TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()'),
    ('refunds', 'invoice_id', 'UUID NOT NULL'),
    ('refunds', 'amount', 'NUMERIC(10,2) NOT NULL'),
    ('refunds', 'reason', 'TEXT NOT NULL'),
    ('refunds', 'status', "VARCHAR(20) NOT NULL DEFAULT 'completed'"),
    ('refunds', 'refunded_at', 'TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()'),
    ('patients', 'age', 'INTEGER'),
    # ('patients', 'aadhar_number', ...) removed: A-21 (0114) encrypts Aadhaar and drops the plaintext column.
    ('patients', 'blood_group', 'VARCHAR(10)'),
    ('patients', 'insurance_provider', 'VARCHAR(255)'),
    ('patients', 'insurance_id', 'VARCHAR(255)'),
    ('patients', 'emergency_contact_name', 'VARCHAR(200)'),
    ('patients', 'emergency_contact_phone', 'VARCHAR(15)'),
    ('patients', 'emergency_contact_relation', 'VARCHAR(50)'),
    ('doctors', 'full_name', 'VARCHAR(255)'),
    ('doctors', 'consultation_fee', 'NUMERIC(10,2) NOT NULL DEFAULT 0.0'),
    ('doctors', 'qualification', 'VARCHAR(500)'),
    ('doctors', 'experience_years', 'INTEGER'),
    ('doctors', 'is_active', 'BOOLEAN NOT NULL DEFAULT TRUE'),
    ('indents', 'amount', 'NUMERIC(12,2)'),
]

LEGACY_TENANT_INDEXES = [
    ('appointments', 'ix_appointments_uhid', ['uhid']),
    ('appointments', 'ix_appointments_patient_id', ['patient_id']),
    ('appointments', 'ix_appointments_doctor_id', ['doctor_id']),
    ('appointments', 'ix_appointments_slot_time', ['slot_time']),
    ('visits', 'ix_visits_patient_id', ['patient_id']),
    ('visits', 'ix_visits_department_id', ['department_id']),
    ('queue_tokens', 'ix_queue_tokens_patient_id', ['patient_id']),
    ('queue_tokens', 'ix_queue_tokens_uhid', ['uhid']),
    ('queue_tokens', 'ix_queue_tokens_visit_id', ['visit_id']),
    ('queue_tokens', 'ix_queue_tokens_department_id', ['department_id']),
    ('queue_tokens', 'ix_queue_tokens_doctor_id', ['doctor_id']),
    ('consultations', 'ix_consultations_visit_id', ['visit_id']),
    ('consultations', 'ix_consultations_uhid', ['uhid']),
    ('vitals', 'ix_vitals_visit_id', ['visit_id']),
    ('vitals', 'ix_vitals_uhid', ['uhid']),
    ('prescriptions', 'ix_prescriptions_visit_id', ['visit_id']),
    ('prescriptions', 'ix_prescriptions_uhid', ['uhid']),
    ('lab_orders', 'ix_lab_orders_visit_id', ['visit_id']),
    ('lab_orders', 'ix_lab_orders_uhid', ['uhid']),
    ('lab_results', 'ix_lab_results_lab_order_id', ['lab_order_id']),
    ('lab_results', 'ix_lab_results_uhid', ['uhid']),
    ('invoices', 'ix_invoices_visit_id', ['visit_id']),
    ('invoices', 'ix_invoices_uhid', ['uhid']),
    ('invoices', 'ix_invoices_pharmacy_dispense_id', ['pharmacy_dispense_id']),
    ('pharmacy_queue', 'ix_pharmacy_queue_prescription_id', ['prescription_id']),
    ('pharmacy_queue', 'ix_pharmacy_queue_uhid', ['uhid']),
    ('patients', 'ix_patients_uhid', ['uhid']),
    ('patients', 'ix_patients_phone', ['phone']),
    ('indents', 'ix_indents_indent_number', ['indent_number']),
    ('indents', 'ix_indents_requested_by_id', ['requested_by_id']),
    ('indents', 'ix_indents_status', ['status']),
]

LEGACY_UHID_NOT_NULL_TABLES = [
    "appointments", "visits", "queue_tokens", "consultations", "vitals",
    "prescriptions", "lab_orders", "lab_results", "pharmacy_queue", "invoices",
]

# Indexes that `alembic upgrade head` did not create before 0097.
INDEXES_ADDED_BY_0097 = {
    "ix_appointments_slot_time", "ix_consultations_visit_id", "ix_indents_requested_by_id",
    "ix_indents_status", "ix_lab_results_lab_order_id", "ix_pharmacy_queue_prescription_id",
}

CATALOG_SQL = """
SELECT 'col', c.table_name || '.' || c.column_name,
       c.data_type || coalesce('(' || c.character_maximum_length || ')', '')
       || coalesce('(' || c.numeric_precision || ',' || c.numeric_scale || ')', '')
       || ' null=' || c.is_nullable || ' default=' || coalesce(c.column_default, '-')
FROM information_schema.columns c WHERE c.table_schema = :s
UNION ALL
SELECT 'idx', i.tablename || '.' || i.indexname, regexp_replace(i.indexdef, ' ON \\S+\\.', ' ON ')
FROM pg_indexes i WHERE i.schemaname = :s
UNION ALL
SELECT 'con', tc.table_name || '.' || tc.constraint_name, tc.constraint_type
FROM information_schema.table_constraints tc WHERE tc.table_schema = :s AND tc.constraint_type <> 'CHECK'
"""


def _run(coro):
    return asyncio.run(coro)


async def _register_tenant(schema: str) -> None:
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(
            text("INSERT INTO public.tenants (id, schema_name, hospital_name, contact_email, is_active, display_token,"
                 " created_at, updated_at) VALUES (:id, :s, 'A02 Test', :e, true, :dt, now(), now())"),
            {"id": uuid.uuid4(), "s": schema, "e": f"{schema}@example.test", "dt": uuid.uuid4().hex},
        )
    await engine.dispose()


async def _drop_tenant(schema: str) -> None:
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await conn.execute(text("DELETE FROM public.tenants WHERE schema_name = :s"), {"s": schema})
    await engine.dispose()


async def _catalog(schema: str) -> dict:
    engine = create_async_engine(PG_URL)
    async with engine.connect() as conn:
        rows = (await conn.execute(text(CATALOG_SQL), {"s": schema})).all()
    await engine.dispose()
    return {(kind, name): detail for kind, name, detail in rows}


async def _apply_legacy_startup_ddl(schema: str) -> None:
    """What ensure_schema did at every startup (DDL part; tables only if present)."""
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        tables = set((await conn.execute(
            text("SELECT table_name FROM information_schema.tables WHERE table_schema = :s"), {"s": schema}
        )).scalars().all())
        for table, column, ddl in LEGACY_TENANT_COLUMNS:
            if table in tables:
                await conn.execute(text(f'ALTER TABLE "{schema}"."{table}" ADD COLUMN IF NOT EXISTS "{column}" {ddl}'))
        for table, name, columns in LEGACY_TENANT_INDEXES:
            if table in tables:
                cols = ", ".join(f'"{c}"' for c in columns)
                await conn.execute(text(f'CREATE INDEX IF NOT EXISTS "{name}" ON "{schema}"."{table}" ({cols})'))
        for table in LEGACY_UHID_NOT_NULL_TABLES:
            if table in tables:
                await conn.execute(text(f'ALTER TABLE "{schema}"."{table}" ALTER COLUMN uhid SET NOT NULL'))
    await engine.dispose()


def _migration_0097():
    path = next((BACKEND_DIR / "alembic" / "versions").glob("0097_*.py"))
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run_0097(schema: str, direction: str) -> None:
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    migration = _migration_0097()

    def _apply(sync_conn):
        sync_conn.execute(text(f'SET search_path TO "{schema}", public'))
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(migration, direction)()

    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        await conn.run_sync(_apply)
    await engine.dispose()


@pytest.fixture
def fresh_tenant():
    schema = f"a02_{uuid.uuid4().hex[:8]}"
    _run(_register_tenant(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop_tenant(schema))


# ── Fresh database ────────────────────────────────────────────────────────────

def test_upgrade_head_alone_produces_the_legacy_startup_schema(fresh_tenant):
    before = _run(_catalog(fresh_tenant))
    _run(_apply_legacy_startup_ddl(fresh_tenant))
    after = _run(_catalog(fresh_tenant))
    changed = {key: (before.get(key), after.get(key)) for key in set(before) | set(after)
               if before.get(key) != after.get(key)}
    assert changed == {}, f"legacy startup DDL still changes the migrated schema: {changed}"


def test_head_has_the_indexes_and_uhid_not_null(fresh_tenant):
    catalog = _run(_catalog(fresh_tenant))
    index_names = {name.split(".", 1)[1] for kind, name in catalog if kind == "idx"}
    assert INDEXES_ADDED_BY_0097 <= index_names
    for table in LEGACY_UHID_NOT_NULL_TABLES:
        assert "null=NO" in catalog[("col", f"{table}.uhid")], table


def test_public_schema_has_the_columns_init_db_used_to_add():
    async def _users_columns():
        engine = create_async_engine(PG_URL)
        async with engine.connect() as conn:
            rows = (await conn.execute(text(
                "SELECT column_name, is_nullable FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = 'users'"))).all()
            unique_username = (await conn.execute(text(
                "SELECT count(*) FROM pg_indexes WHERE schemaname = 'public' AND tablename = 'users' "
                "AND indexdef ILIKE 'CREATE UNIQUE INDEX%(username)%'"))).scalar()
        await engine.dispose()
        return dict(rows), unique_username

    columns, unique_username = _run(_users_columns())
    assert columns["username"] == "NO"
    assert columns["must_change_password"] == "NO"
    assert {"phone", "tenant_name", "password_changed_at"} <= set(columns)
    assert unique_username == 1


# ── Existing database (pre-0097) ─────────────────────────────────────────────

async def _seed_rows_missing_uhid(schema: str) -> dict:
    """Pre-0097 state with rows lacking uhid: one linked to a patient through each
    backfill path, and one orphan (FK dropped, as in legacy databases without it)."""
    ids = {k: uuid.uuid4() for k in ("patient", "visit", "token", "orphan")}
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        await conn.execute(text(f'SET search_path TO "{schema}", public'))
        await conn.execute(text(
            "INSERT INTO patients (id, uhid, first_name, last_name, gender, phone) "
            "VALUES (:id, 'UH-A02-0001', 'Test', 'Patient', 'other', '0000000000')"), {"id": ids["patient"]})
        await conn.execute(text(
            "INSERT INTO visits (id, patient_id, facility_id, uhid) VALUES (:id, :p, :f, NULL)"),
            {"id": ids["visit"], "p": ids["patient"],
             # A-06: visits.facility_id references facilities (the FK from 0100 is present here)
             "f": (await conn.execute(text("SELECT id FROM facilities WHERE is_default"))).scalar_one()})
        await conn.execute(text(
            "INSERT INTO queue_tokens (id, patient_id, token_no, queue_type, token_date, token_scope, uhid) "
            "VALUES (:id, :p, 1, 'consultation', current_date, 'queue:consultation', NULL)"),
            {"id": ids["token"], "p": ids["patient"]})
        fk = (await conn.execute(text(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'queue_tokens'::regclass AND contype = 'f' "
            "AND pg_get_constraintdef(oid) LIKE 'FOREIGN KEY (patient_id)%'"))).scalar_one()
        await conn.execute(text(f'ALTER TABLE queue_tokens DROP CONSTRAINT "{fk}"'))
        await conn.execute(text(
            "INSERT INTO queue_tokens (id, patient_id, token_no, queue_type, token_date, token_scope, uhid) "
            "VALUES (:id, :p, 2, 'consultation', current_date, 'queue:consultation', NULL)"),
            {"id": ids["orphan"], "p": uuid.uuid4()})
    await engine.dispose()
    return ids


async def _uhids(schema: str, ids: dict) -> dict:
    engine = create_async_engine(PG_URL)
    async with engine.connect() as conn:
        visit = (await conn.execute(text(f'SELECT uhid FROM "{schema}".visits WHERE id = :id'),
                                    {"id": ids["visit"]})).scalar_one()
        tokens = dict((await conn.execute(text(f'SELECT id, uhid FROM "{schema}".queue_tokens'))).all())
    await engine.dispose()
    return {"visit": visit, "token": tokens[ids["token"]], "orphan": tokens[ids["orphan"]]}


def test_existing_database_with_missing_uhid_upgrades_and_is_idempotent(fresh_tenant):
    schema = fresh_tenant
    _run(_run_0097(schema, "downgrade"))               # back to the pre-0097 schema
    before = _run(_catalog(schema))
    assert "null=YES" in before[("col", "queue_tokens.uhid")]
    assert not INDEXES_ADDED_BY_0097 & {n.split(".", 1)[1] for k, n in before if k == "idx"}

    ids = _run(_seed_rows_missing_uhid(schema))
    _run(_run_0097(schema, "upgrade"))
    assert _run(_uhids(schema, ids)) == {"visit": "UH-A02-0001", "token": "UH-A02-0001", "orphan": "UNKNOWN"}
    after = _run(_catalog(schema))
    assert "null=NO" in after[("col", "queue_tokens.uhid")]
    assert INDEXES_ADDED_BY_0097 <= {n.split(".", 1)[1] for k, n in after if k == "idx"}

    _run(_run_0097(schema, "upgrade"))                 # second run: no error, no change
    assert _run(_catalog(schema)) == after


# ── Startup runs no DDL ──────────────────────────────────────────────────────

def test_init_db_runs_no_ddl():
    from app.db.engine import engine as app_engine, init_db

    statements: list[str] = []

    def _record(conn, cursor, statement, *args):
        statements.append(statement)

    async def _go():
        event.listen(app_engine.sync_engine, "before_cursor_execute", _record)
        try:
            await init_db()
        finally:
            event.remove(app_engine.sync_engine, "before_cursor_execute", _record)
            await app_engine.dispose()

    _run(_go())
    ddl = [s for s in statements if any(word in s.upper() for word in ("ALTER ", "CREATE ", "DROP ", "DO $$"))]
    assert ddl == []


def test_entrypoint_and_codebase_no_longer_run_ensure_schema():
    assert "ensure_schema" not in (BACKEND_DIR / "entrypoint.sh").read_text()
    assert not (BACKEND_DIR / "app" / "scripts" / "ensure_schema.py").exists()
