"""
A-04 — Worker process.

Acceptance criteria:
  * Two worker instances never process the same event twice (concurrent claims on
    real PostgreSQL, separate connection pools).
  * A handler that raises is retried, then marked dead with the error recorded.
  * The API process (uvicorn) starts no background loops.

Also covers: backoff, events without a handler, lease expiry / crash recovery
(a stale worker cannot overwrite the new owner's result), the tenant-aware
periodic scheduler (and that two workers never run the same job at once), and
the `python -m app.worker` entry point.
"""
import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import settings
from app.services.tenant_provisioning import run_tenant_migrations_sync
from app.worker.outbox_consumer import HandlerRegistry, OutboxConsumer, backoff_seconds
from app.worker.scheduler import PeriodicJob, Scheduler

PG_URL = settings.DATABASE_URL


def _run(coro):
    return asyncio.run(coro)


# ── fixtures ──────────────────────────────────────────────────────────────────

async def _register_tenant(schema: str) -> None:
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
        await conn.execute(
            text("INSERT INTO public.tenants (id, schema_name, hospital_name, contact_email, is_active, display_token,"
                 " created_at, updated_at) VALUES (:id, :s, 'A04 Test', :e, true, :dt, now(), now())"),
            {"id": uuid.uuid4(), "s": schema, "e": f"{schema}@example.test", "dt": uuid.uuid4().hex},
        )
    await engine.dispose()


async def _drop_tenant(schema: str) -> None:
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        await conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await conn.execute(text("DELETE FROM public.tenants WHERE schema_name = :s"), {"s": schema})
    await engine.dispose()


@pytest.fixture(scope="module")
def tenant_schema():
    schema = f"a04_{uuid.uuid4().hex[:8]}"
    _run(_register_tenant(schema))
    try:
        run_tenant_migrations_sync(schema)
        yield schema
    finally:
        _run(_drop_tenant(schema))


@pytest.fixture()
def schema(tenant_schema):
    """Each test starts with an empty outbox."""
    async def _clear():
        engine = create_async_engine(PG_URL)
        async with engine.begin() as conn:
            await conn.execute(text(f'DELETE FROM "{tenant_schema}".outbox_events'))
        await engine.dispose()
    _run(_clear())
    return tenant_schema


async def _insert_events(schema: str, n: int, event_type: str = "test.event") -> list[uuid.UUID]:
    ids = [uuid.uuid4() for _ in range(n)]
    engine = create_async_engine(PG_URL)
    async with engine.begin() as conn:
        for event_id in ids:
            await conn.execute(
                text(f'INSERT INTO "{schema}".outbox_events (id, event_type, aggregate_type, aggregate_id, payload)'
                     " VALUES (:id, :et, 'test', :agg, '{}'::jsonb)"),
                {"id": event_id, "et": event_type, "agg": uuid.uuid4()},
            )
    await engine.dispose()
    return ids


async def _rows(schema: str) -> dict:
    engine = create_async_engine(PG_URL)
    async with engine.connect() as conn:
        rows = (await conn.execute(text(
            f'SELECT id, status, attempts, last_error, processed_at, available_at FROM "{schema}".outbox_events'
        ))).mappings().all()
    await engine.dispose()
    return {r["id"]: dict(r) for r in rows}


class _Pool:
    """A worker instance's own engine / connection pool."""

    def __init__(self):
        self.engine = create_async_engine(PG_URL, pool_size=2, max_overflow=0)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def dispose(self):
        await self.engine.dispose()


def _consumer(pool: _Pool, registry: HandlerRegistry, **kw) -> OutboxConsumer:
    kw.setdefault("batch_size", 5)
    kw.setdefault("max_attempts", 3)
    kw.setdefault("lease_seconds", 300)
    kw.setdefault("backoff_base_seconds", 0)
    kw.setdefault("backoff_max_seconds", 0)
    return OutboxConsumer(session_factory=pool.factory, registry=registry, **kw)


# ── acceptance: two workers never process the same event twice ────────────────

def test_concurrent_claims_are_disjoint(schema):
    async def go():
        ids = await _insert_events(schema, 40)
        pools = [_Pool() for _ in range(4)]
        consumers = [_consumer(p, HandlerRegistry(), batch_size=10) for p in pools]
        try:
            claims = await asyncio.gather(*(c.claim(schema) for c in consumers))
        finally:
            for p in pools:
                await p.dispose()
        claimed = [m.id for batch in claims for m in batch]
        return ids, claimed, claims

    ids, claimed, claims = _run(go())
    assert len(claimed) == len(set(claimed)), "an event was claimed by two workers"
    assert set(claimed) == set(ids)
    assert all(len(batch) == 10 for batch in claims)


def test_two_workers_process_each_event_exactly_once(schema):
    calls: list[uuid.UUID] = []

    async def go():
        ids = await _insert_events(schema, 30)
        registry = HandlerRegistry()

        @registry.register("test.event")
        async def handler(message):
            calls.append(message.id)
            await asyncio.sleep(0.005)  # widen the window for overlap

        pools = [_Pool(), _Pool()]
        workers = [_consumer(p, registry, batch_size=3) for p in pools]

        async def drain(worker):
            while await worker.process_tenant(schema):
                pass

        try:
            await asyncio.gather(*(drain(w) for w in workers))
        finally:
            for p in pools:
                await p.dispose()
        return ids, await _rows(schema)

    ids, rows = _run(go())
    assert sorted(calls) == sorted(ids), "every event handled exactly once"
    assert all(r["status"] == "done" and r["attempts"] == 1 and r["processed_at"] for r in rows.values())


# ── acceptance: failing handler is retried, then dead with the error ──────────

def test_failing_handler_is_retried_then_marked_dead(schema):
    attempts_seen = []

    async def go():
        [event_id] = await _insert_events(schema, 1, "test.fails")
        registry = HandlerRegistry()

        @registry.register("test.fails")
        async def handler(message):
            attempts_seen.append(message.attempts)
            raise RuntimeError("provider timeout")

        pool = _Pool()
        worker = _consumer(pool, registry, max_attempts=3)
        snapshots = []
        try:
            for _ in range(3):
                await worker.process_tenant(schema)
                snapshots.append((await _rows(schema))[event_id])
            # dead events are never claimed again
            assert await worker.process_tenant(schema) == 0
        finally:
            await pool.dispose()
        return snapshots

    first, second, third = _run(go())
    assert attempts_seen == [1, 2, 3]
    assert (first["status"], first["attempts"]) == ("pending", 1)
    assert (second["status"], second["attempts"]) == ("pending", 2)
    assert "RuntimeError: provider timeout" in first["last_error"]
    assert (third["status"], third["attempts"]) == ("dead", 3)
    assert "RuntimeError: provider timeout" in third["last_error"]
    assert third["processed_at"] is None


def test_retry_is_delayed_by_exponential_backoff(schema):
    async def go():
        [event_id] = await _insert_events(schema, 1, "test.fails")
        registry = HandlerRegistry()
        registry.register("test.fails")(AsyncMock(side_effect=ValueError("boom")))
        pool = _Pool()
        worker = _consumer(pool, registry, max_attempts=5, backoff_base_seconds=60, backoff_max_seconds=3600)
        try:
            before = datetime.now(timezone.utc)
            await worker.process_tenant(schema)
            row = (await _rows(schema))[event_id]
            # not available again yet, so a second pass claims nothing
            assert await worker.process_tenant(schema) == 0
        finally:
            await pool.dispose()
        return before, row

    before, row = _run(go())
    assert row["status"] == "pending"
    assert row["available_at"] >= before + timedelta(seconds=55)


def test_backoff_doubles_and_is_capped():
    assert [backoff_seconds(a, 10, 100) for a in (1, 2, 3, 4, 5)] == [10, 20, 40, 80, 100]


def test_event_without_handler_is_marked_done(schema):
    async def go():
        [event_id] = await _insert_events(schema, 1, "nobody.listens")
        pool = _Pool()
        try:
            assert await _consumer(pool, HandlerRegistry()).process_tenant(schema) == 1
        finally:
            await pool.dispose()
        return (await _rows(schema))[event_id]

    row = _run(go())
    assert row["status"] == "done" and row["processed_at"] is not None


def test_handler_runs_in_tenant_context(schema):
    seen = {}

    async def go():
        from app.db.engine import tenant_schema_var

        await _insert_events(schema, 1)
        registry = HandlerRegistry()

        @registry.register("test.event")
        async def handler(message):
            seen["var"] = tenant_schema_var.get()
            seen["schema"] = message.tenant_schema

        pool = _Pool()
        try:
            await _consumer(pool, registry).process_tenant(schema)
        finally:
            await pool.dispose()

    _run(go())
    assert seen == {"var": schema, "schema": schema}


# ── crash recovery: expired lease ─────────────────────────────────────────────

def test_expired_lease_is_reclaimed_and_stale_worker_cannot_overwrite(schema):
    async def go():
        [event_id] = await _insert_events(schema, 1)
        pool_a, pool_b = _Pool(), _Pool()
        registry = HandlerRegistry()
        a = _consumer(pool_a, registry, lease_seconds=300)
        b = _consumer(pool_b, registry, lease_seconds=300)
        try:
            [claimed_by_a] = await a.claim(schema)
            assert await b.claim(schema) == []          # lease still held by A
            # A "crashes"; its lease expires. Set in the database: a one-second lease ran out by itself on a slow machine.
            async with pool_b.factory() as session:
                await session.execute(text(f'UPDATE "{schema}".outbox_events SET available_at = now() - interval \'1 second\''))
                await session.commit()
            [claimed_by_b] = await b.claim(schema)
            assert claimed_by_b.attempts == 2
            # A wakes up and reports failure: must not touch B's claim
            await a.record_failure(claimed_by_a, RuntimeError("late"))
            mid = (await _rows(schema))[event_id]
            await b.record_success(claimed_by_b)
        finally:
            await pool_a.dispose()
            await pool_b.dispose()
        return mid, (await _rows(schema))[event_id]

    mid, final = _run(go())
    assert (mid["status"], mid["attempts"], mid["last_error"]) == ("processing", 2, None)
    assert final["status"] == "done"


# ── scheduler ─────────────────────────────────────────────────────────────────

def test_scheduler_runs_due_jobs_once_per_interval():
    calls = []

    async def go():
        pool = _Pool()
        job = PeriodicJob(name=f"a04-job-{uuid.uuid4().hex[:6]}", interval_seconds=60,
                          func=AsyncMock(side_effect=lambda: calls.append(1)))
        scheduler = Scheduler([job], session_factory=pool.factory)
        t0 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        try:
            ran = [await scheduler.run_due(now=t0),
                   await scheduler.run_due(now=t0 + timedelta(seconds=30)),
                   await scheduler.run_due(now=t0 + timedelta(seconds=61))]
        finally:
            await pool.dispose()
        return job.name, ran

    name, ran = _run(go())
    assert ran == [[name], [], [name]]
    assert len(calls) == 2


def test_tenant_aware_job_runs_once_per_active_tenant(tenant_schema):
    seen = []

    async def go():
        pool = _Pool()

        async def per_tenant(schema_name):
            seen.append(schema_name)

        job = PeriodicJob(name=f"a04-tenant-{uuid.uuid4().hex[:6]}", interval_seconds=60,
                          func=per_tenant, per_tenant=True)
        try:
            await Scheduler([job], session_factory=pool.factory).run_due()
        finally:
            await pool.dispose()

    _run(go())
    assert seen.count(tenant_schema) == 1
    assert len(seen) == len(set(seen))


def test_a_failing_tenant_does_not_stop_other_tenants(tenant_schema):
    seen = []

    async def go():
        pool = _Pool()

        async def per_tenant(schema_name):
            seen.append(schema_name)
            raise RuntimeError("tenant job failed")

        job = PeriodicJob(name=f"a04-fail-{uuid.uuid4().hex[:6]}", interval_seconds=60,
                          func=per_tenant, per_tenant=True)
        try:
            await Scheduler([job], session_factory=pool.factory).run_due()
        finally:
            await pool.dispose()

    _run(go())
    assert tenant_schema in seen


def test_two_workers_never_run_the_same_job_at_the_same_time():
    running, overlaps, runs = [0], [0], [0]

    async def go():
        name = f"a04-lock-{uuid.uuid4().hex[:6]}"

        async def slow():
            running[0] += 1
            overlaps[0] = max(overlaps[0], running[0])
            runs[0] += 1
            await asyncio.sleep(0.3)
            running[0] -= 1

        pools = [_Pool(), _Pool()]
        schedulers = [Scheduler([PeriodicJob(name=name, interval_seconds=60, func=slow)], session_factory=p.factory)
                      for p in pools]
        try:
            await asyncio.gather(*(s.run_due() for s in schedulers))
        finally:
            for p in pools:
                await p.dispose()

    _run(go())
    assert overlaps[0] == 1
    assert runs[0] == 1


def test_routing_expiry_is_a_worker_job():
    from app.worker.jobs import default_jobs
    from app.services.routing_expiry_worker import expire_all_tenant_routes

    jobs = {job.name: job for job in default_jobs()}
    assert jobs["routing_expiry"].func is expire_all_tenant_routes
    assert jobs["routing_expiry"].interval_seconds == 30


# ── acceptance: the API process starts no background loops ────────────────────

def test_api_lifespan_starts_no_background_loops():
    from app import main

    created = []
    real_create_task = asyncio.create_task

    def spy(coro, *a, **kw):
        created.append(getattr(coro, "__qualname__", repr(coro)))
        return real_create_task(coro, *a, **kw)

    async def go():
        with patch.object(main, "init_db", AsyncMock()), \
             patch.object(main, "start_redis_subscriber", AsyncMock()), \
             patch.object(main, "stop_redis_subscriber", AsyncMock()), \
             patch("asyncio.create_task", side_effect=spy):
            async with main.lifespan(main.app):
                pass

    _run(go())
    assert created == []
    assert not hasattr(main, "routing_expiry_loop")


def test_worker_entry_point_runs_one_cycle():
    from app.worker import __main__ as entry

    with patch("app.worker.runner.Worker.run_cycle", new=AsyncMock(return_value=0)) as cycle:
        assert entry.main(["--once"]) == 0
    cycle.assert_awaited_once()


def test_systemd_unit_runs_the_worker_module():
    from pathlib import Path

    unit = Path(__file__).resolve().parents[2] / "infra" / "systemd" / "hms-worker.service"
    content = unit.read_text()
    assert "-m app.worker" in content
    assert "Restart=" in content
