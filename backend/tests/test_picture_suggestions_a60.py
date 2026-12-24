"""A-60: a local model suggests approved pictures from the notes (PostgreSQL + Redis; the model itself is faked)."""
import asyncio
import json
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.v1 import patient_pictures as api
from app.core import redis_client
from app.core.config import Settings, settings
from app.models.tenant.patient_picture import PatientPicture
from app.schemas.patient_picture import PictureSuggestionRequest
from app.services import picture_suggestions as svc
from app.services.outbox import EventType
from app.services.tenant_provisioning import run_tenant_migrations_sync
from app.worker.outbox_consumer import HandlerRegistry, OutboxConsumer
from tests.test_facilities_a06 import _drop, _fetch, _register, _run
from tests.test_walkins_a09 import _engine, _with_session

NOTES = "Chief complaint: ear ache for two days"


# ── Where the notes may go ───────────────────────────────────────────────────

@pytest.mark.parametrize("url", ["https://api.example.com", "http://8.8.8.8:80", "ftp://127.0.0.1", "127.0.0.1:8190"])
def test_the_model_address_must_be_inside_the_hospital(url):
    with pytest.raises(ValidationError):
        Settings(PICTURE_MODEL_URL=url)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8190", "http://localhost:8190", "http://10.0.0.5:8190"])
def test_local_addresses_are_accepted_and_empty_means_off(url):
    assert Settings(PICTURE_MODEL_URL=url).PICTURE_MODEL_URL == url
    assert Settings(PICTURE_MODEL_URL="").PICTURE_MODEL_URL is None


# ── Talking to the model ─────────────────────────────────────────────────────

def _model(monkeypatch, content, status=200):
    """Fake the model server; returns the client options and requests it saw."""
    seen = SimpleNamespace(options=None, bodies=[])
    real = httpx.AsyncClient

    def answer(request):
        seen.bodies.append(json.loads(request.content))
        return httpx.Response(status, json={"choices": [{"message": {"content": content}}]})

    def client(**options):
        seen.options = options
        return real(transport=httpx.MockTransport(answer), **options)

    monkeypatch.setattr(settings, "PICTURE_MODEL_URL", "http://127.0.0.1:8190/")
    monkeypatch.setattr(svc.httpx, "AsyncClient", client)
    return seen


@pytest.mark.asyncio
async def test_the_model_may_only_pick_from_the_list(monkeypatch):
    seen = _model(monkeypatch, '{"pictures": [2, 2, 9, 0, -1, "1", true, 1]}')
    assert await svc.ask_local_model(["Gallstones", "Middle ear"], NOTES) == [1, 0]
    body = seen.bodies[0]
    assert "1. Gallstones\n2. Middle ear" in body["messages"][0]["content"]
    assert body["messages"][1] == {"role": "user", "content": NOTES}
    items = body["response_format"]["json_schema"]["schema"]["properties"]["pictures"]["items"]
    assert items["enum"] == [0, 1, 2]   # 0: none of these
    assert seen.options["trust_env"] is False   # never through a proxy


@pytest.mark.asyncio
async def test_none_of_these_means_no_picture(monkeypatch):
    _model(monkeypatch, '{"condition": "Gout", "pictures": [0, 1]}')
    assert await svc.ask_local_model(["Gallstones"], NOTES) == []


@pytest.mark.parametrize("content,status", [("not json", 200), ('{"other": 1}', 200), ("{}", 500)])
@pytest.mark.asyncio
async def test_a_bad_answer_is_an_error(monkeypatch, content, status):
    _model(monkeypatch, content, status)
    with pytest.raises(Exception):
        await svc.ask_local_model(["Gallstones"], NOTES)


# ── From the doctor's request to the answer ──────────────────────────────────

@pytest.fixture(scope="module")
def tenant():
    schema = f"a60_{uuid.uuid4().hex[:8]}"
    _run(_register(schema))
    try:
        run_tenant_migrations_sync(schema)

        async def add(session):
            for title, status in (("Gallstones", "APPROVED"), ("Middle ear", "APPROVED"), ("Unchecked ear", "PENDING"),
                                  ("Old ear", "RETIRED")):
                session.add(PatientPicture(title=title, icd10_codes=["H66"], source="Hospital", licence="Own work",
                                           storage_key="x", content_type="image/png", status=status, uploaded_by=uuid.uuid4()))
            await session.commit()
        _run(_with_session(schema, add))
        yield schema
    finally:
        _run(_drop(schema))


@pytest.fixture
def ctx(tenant, monkeypatch):
    """Runs a coroutine function with its own Redis client; one event loop per test."""
    monkeypatch.setattr(settings, "PICTURE_MODEL_URL", "http://127.0.0.1:8190")
    doctor = {"sub": str(uuid.uuid4()), "role": "doctor", "tenant_schema": tenant}

    def run(fn):
        async def go():
            redis_client._client = None
            engine = _engine(tenant)
            factory = async_sessionmaker(engine, expire_on_commit=False)

            async def ask(notes=NOTES, user=doctor):
                async with factory() as s:
                    return (await api.suggest_pictures(PictureSuggestionRequest(notes=notes), session=s, current_user=user))["id"]

            async def read(request_id, user=doctor):
                async with factory() as s:
                    return await api.read_picture_suggestions(request_id, session=s, current_user=user)

            async def work(ask_model):
                suggester, registry = svc.PictureSuggester(factory, ask=ask_model), HandlerRegistry()
                suggester.register(registry)
                await OutboxConsumer(factory, registry).process_tenant(tenant)
                return suggester
            try:
                return await fn(SimpleNamespace(ask=ask, read=read, work=work, doctor=doctor, redis=redis_client.get_redis()))
            finally:
                await redis_client.get_redis().aclose()
                redis_client._client = None
                await engine.dispose()
        return asyncio.run(go())
    return run


def test_only_approved_pictures_are_offered_and_the_notes_are_gone_afterwards(ctx, tenant):
    offered = []

    async def pick_ear(titles, notes):
        offered.append((list(titles), notes))
        return [1]

    async def go(c):
        request_id = await c.ask()
        keys = [k async for k in c.redis.scan_iter(f"picture-suggestion:*:{tenant}:{request_id}")]
        assert len(keys) == 2
        for key in keys:
            assert "ear ache" not in await c.redis.get(key)   # sealed
            assert 0 < await c.redis.ttl(key) <= svc.KEEP_SECONDS
        assert (await c.read(request_id))["status"] == "pending"
        await (await c.work(pick_ear)).drain()
        answer = await c.read(request_id)
        assert (answer["status"], [p.title for p in answer["pictures"]]) == ("done", ["Middle ear"])
        assert not await c.redis.exists(svc._key("notes", tenant, request_id))
        for stranger in ({**c.doctor, "sub": str(uuid.uuid4())}, {**c.doctor, "tenant_schema": "someone_else"}):
            with pytest.raises(HTTPException) as exc:
                await c.read(request_id, stranger)
            assert exc.value.status_code == 404
        return request_id

    request_id = ctx(go)
    assert offered == [(["Gallstones", "Middle ear"], NOTES)]
    event = _run(_fetch(tenant, f"SELECT payload, status FROM outbox_events WHERE aggregate_id = '{request_id}'"))[0]
    assert (event["status"], json.loads(event["payload"]) if isinstance(event["payload"], str) else event["payload"]) == ("done", {})


def test_a_slow_model_does_not_hold_up_the_worker_and_gets_one_request_at_a_time(ctx):
    async def go(c):
        release, running, most = asyncio.Event(), 0, 0

        async def slow(titles, notes):
            nonlocal running, most
            running += 1
            most = max(most, running)
            await release.wait()
            running -= 1
            return []
        ids = [await c.ask(), await c.ask()]
        suggester = await asyncio.wait_for(c.work(slow), timeout=5)   # returns while the model is still busy
        assert [(await c.read(i))["status"] for i in ids] == ["pending", "pending"]
        release.set()
        await suggester.drain()
        assert [(await c.read(i))["status"] for i in ids] == ["done", "done"]
        assert most == 1
    ctx(go)


def test_a_failing_model_is_reported_without_logging_the_notes(ctx, caplog):
    async def broken(titles, notes):
        raise RuntimeError(f"cannot read: {notes}")

    async def go(c):
        request_id = await c.ask()
        await (await c.work(broken)).drain()
        assert (await c.read(request_id))["status"] == "failed"
    ctx(go)
    assert "RuntimeError" in caplog.text and "ear ache" not in caplog.text


def test_a_picture_retired_after_the_answer_is_left_out(ctx, tenant):
    async def go(c):
        request_id = await c.ask()

        async def pick_both(titles, notes):
            return [0, 1]
        await (await c.work(pick_both)).drain()
        await _set_gallstones(tenant, "RETIRED")
        try:
            return [p.title for p in (await c.read(request_id))["pictures"]]
        finally:
            await _set_gallstones(tenant, "APPROVED")
    assert ctx(go) == ["Middle ear"]


async def _set_gallstones(schema, status):
    async def go(session):
        picture = await session.scalar(api.select(PatientPicture).where(PatientPicture.title == "Gallstones"))
        picture.status = status
        await session.commit()
    await _with_session(schema, go)


def test_refusals(ctx, monkeypatch):
    def refused(fn):
        with pytest.raises(HTTPException) as exc:
            ctx(fn)
        return exc.value.status_code

    assert refused(lambda c: c.ask("   ")) == 422

    async def eleven(c):
        for _ in range(11):
            await c.ask(user={**c.doctor, "sub": "busy-" + c.doctor["sub"]})
    assert refused(eleven) == 429
    monkeypatch.setattr(settings, "PICTURE_MODEL_URL", None)
    assert refused(lambda c: c.ask()) == 409


def test_only_doctors_ask():
    for path in ("/suggestions", "/suggestions/{request_id}"):
        route = next(r for r in api.router.routes if r.path == path)
        guard = next(d.call for d in route.dependant.dependencies if d.name == "current_user")
        assert next(c.cell_contents for c in guard.__closure__ if isinstance(c.cell_contents, tuple)) == ("doctor",)


def test_the_worker_handles_the_event():
    from app.worker.runner import Worker
    assert Worker().consumer.registry.get(EventType.PICTURE_SUGGESTION_REQUESTED) is not None
