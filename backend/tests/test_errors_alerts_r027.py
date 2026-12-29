"""HMS-R027: a fault reaches the person on call within minutes, can be found by its code, and logs no patient data."""
import io
import json
import logging
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
import redis
from fastapi import FastAPI, HTTPException
from sqlalchemy.exc import IntegrityError

from app import ops_check
from app.core import error_log
from app.core.config import settings
from app.main import app as hms
from tests.test_billing_carryovers_a50 import tenant  # noqa: F401
from tests.test_facilities_a06 import _exec, _run

REPO = Path(__file__).resolve().parents[2]
NAME, PHONE = "Meenakshi Testperson", "9876501234"


# ── The log ───────────────────────────────────────────────────────────────────

class _Refused(Exception):
    sqlstate, constraint_name = "23505", "uq_patients_phone"


def _store_patient():
    try:
        raise _Refused(f"Key (phone)=({PHONE}) already exists")
    except _Refused as cause:
        raise IntegrityError("INSERT INTO patients", {"first_name": NAME, "phone": PHONE}, cause) from cause


@pytest.fixture
def client_and_log():
    app = FastAPI()
    app.add_middleware(error_log.RequestErrorMiddleware)
    app.get("/patients/{uhid}")(lambda uhid: _store_patient())

    @app.get("/refused")
    def refused():
        raise HTTPException(409, "Taken")

    @app.get("/caught")
    def caught():
        raise HTTPException(500, "Could not save")

    stream, handler = io.StringIO(), None
    handler = logging.StreamHandler(stream)
    handler.setFormatter(error_log.SafeFormatter("%(levelname)s %(message)s"))
    logging.getLogger("app.core.error_log").addHandler(handler)

    async def get(path, **headers):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            return await client.get(path, headers=headers)
    yield get, stream
    logging.getLogger("app.core.error_log").removeHandler(handler)


@pytest.mark.asyncio
async def test_a_fault_is_logged_with_its_code_and_place_and_without_the_patient(client_and_log):
    get, log = client_and_log
    answer = await get("/patients/UH-77")
    code = answer.json()["request_id"]
    assert answer.status_code == 500 and answer.headers["x-request-id"] == code and code[:8] in answer.json()["detail"]
    text = log.getvalue()
    assert code in text and "route=GET /patients/{uhid}" in text and "IntegrityError[23505 uq_patients_phone]" in text
    assert "_store_patient" in text                        # where it happened
    for private in (NAME, PHONE, "UH-77", "INSERT"):
        assert private not in text and private not in answer.text


@pytest.mark.asyncio
async def test_refusals_are_no_faults_and_a_caught_500_is(client_and_log):
    get, log = client_and_log
    assert (await get("/refused")).status_code == 409 and log.getvalue() == ""
    answer = await get("/caught", **{"X-Request-ID": "chosen-by-nginx"})
    assert answer.json() == {"detail": "Could not save"} and answer.headers["x-request-id"] == "chosen-by-nginx"
    assert "request answered 500 request_id=chosen-by-nginx" in log.getvalue()
    assert (await get("/refused", **{"X-Request-ID": "a b\tforged line"})).headers["x-request-id"] != "a b\tforged line"


def test_every_log_line_is_masked_and_other_handlers_do_not_bring_the_text_back():
    formatter = error_log.SafeFormatter("%(message)s")
    record = logging.LogRecord("x", logging.ERROR, __file__, 1, f"no answer from +91 {PHONE}, order_{PHONE}", None, None)
    assert formatter.format(record) == f"no answer from [phone], order_{PHONE}"
    try:
        _store_patient()
    except IntegrityError:
        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "job failed", None, sys.exc_info())
    logging.Formatter().format(record)                     # caches the full text on the record
    assert NAME not in formatter.format(record) and "_Refused[23505 uq_patients_phone]" in formatter.format(record)


def test_request_lines_hold_no_search_token_or_document_link(capsys):
    error_log.start_error_log("api")
    seen = []
    handler = logging.Handler()
    handler.emit = lambda record: seen.append(record.getMessage())
    access, server = logging.getLogger("uvicorn.access"), logging.getLogger("uvicorn.error")
    levels = access.level, server.level
    try:
        for log in (access, server):
            log.addHandler(handler)
            log.setLevel(logging.INFO)
        access.info('%s - "%s %s HTTP/%s" %d', "10.0.0.5:1", "GET", "/api/v1/patients?search=Meenakshi&page=1", "1.1", 200)
        access.info('%s - "%s %s HTTP/%s" %d', "10.0.0.5:1", "GET", "/api/public/v1/documents/eyJhbGciOi.x.y", "1.1", 200)
        server.info('%s - "WebSocket %s" [accepted]', "10.0.0.5:1", "/ws/hosp/queue?token=eyJhbGciOi.x.y")
    finally:
        error_log.stop_error_log()
        for log, level in zip((access, server), levels):
            log.removeHandler(handler)
            log.setLevel(level)
    assert seen == ['10.0.0.5:1 - "GET /api/v1/patients?[left out] HTTP/1.1" 200', '10.0.0.5:1 - "GET /api/public/v1/documents/[link] HTTP/1.1" 200',
                    '10.0.0.5:1 - "WebSocket /ws/hosp/queue?[left out]" [accepted]']


def test_the_whole_app_answers_with_a_request_id():
    async def ask():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=hms), base_url="http://t") as client:
            return await client.get("/health")
    assert _run(ask()).headers["x-request-id"]


# ── What the check on the server reads ────────────────────────────────────────

@pytest.fixture
def store(monkeypatch):
    key = f"hms:errors:test:{uuid.uuid4().hex}"
    monkeypatch.setattr(error_log, "ERRORS_KEY", key)
    monkeypatch.setattr(ops_check, "ERRORS_KEY", key)
    client = redis.Redis.from_url(settings.REDIS_URL, decode_responses=True)
    yield client, key
    client.delete(key)


def _errors(since=0.0):
    async def ask():
        from app.core import redis_client
        redis_client._client = None                        # one per event loop
        try:
            return await ops_check.recent_errors(since)
        finally:
            await redis_client._client.aclose()
            redis_client._client = None
    return _run(ask())


def test_errors_of_the_api_and_the_worker_are_kept_for_the_alert(store):
    client, key = store
    error_log.start_error_log("worker")
    try:
        try:
            _store_patient()
        except IntegrityError:
            logging.getLogger("app.worker.scheduler").exception("periodic job failed")
        both = {"route": "POST /api/v1/vitals", "request_id": "r-1"}
        try:
            _store_patient()
        except IntegrityError as exc:
            logging.getLogger("app.core.error_log").error("request failed", exc_info=exc, extra=both)
        logging.getLogger("app.core.error_log").error("request answered 500", extra=both)
        logging.getLogger("app.worker").warning("not an error")
    finally:
        error_log.stop_error_log()                         # waits until everything is written
    assert client.llen(key) == 3 and 0 < client.ttl(key) <= error_log.ERRORS_TTL_SECONDS
    assert NAME not in "".join(client.lrange(key, 0, -1))
    request, job = _errors()
    assert (request["request_id"], request["route"]) == ("r-1", "POST /api/v1/vitals") and request["kind"].startswith("IntegrityError")
    assert (job["source"], job["request_id"]) == ("worker", None)
    assert _errors(since=time.time()) == []


def test_waiting_and_given_up_jobs_and_failed_messages_are_counted(tenant):  # noqa: F811
    schema, now = tenant[0], datetime.now(timezone.utc)

    async def counts():
        from app.db.engine import AsyncSessionLocal, engine
        try:
            return await ops_check.queues((now - timedelta(minutes=15)).timestamp(), AsyncSessionLocal)
        finally:
            await engine.dispose()
    before = _run(counts())
    for status, at in (("dead", now), ("pending", now - timedelta(minutes=400)), ("pending", now + timedelta(minutes=9)), ("done", now)):
        _run(_exec(schema, "INSERT INTO outbox_events (id, event_type, aggregate_type, aggregate_id, payload, available_at, status, attempts)"
                           " VALUES (gen_random_uuid(), 'test', 'visit', gen_random_uuid(), '{}', :at, :st, 0)", at=at, st=status))
    after = _run(counts())
    assert after["dead_events"] == before["dead_events"] + 1
    assert 399 <= after["oldest_event_minutes"] < 402 and after["failed_messages"] == before["failed_messages"]


def test_the_check_runs_as_the_server_runs_it():
    run = subprocess.run([sys.executable, "-m", "app.ops_check", "--errors-since", str(time.time()), "--messages-since", str(time.time())],
                         cwd=REPO / "backend", capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr[-500:]
    assert set(json.loads(run.stdout)) == {"errors", "examples", "dead_events", "oldest_event_minutes", "failed_messages"}


# ── The drill: who is told what ───────────────────────────────────────────────

class Drill:
    def __init__(self, root: Path):
        self.root, self.alerts, self.failing, self.hook_works = root, [], None, True
        drill = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self._answer(503 if drill.failing else 200, {"failing": drill.failing})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if drill.hook_works:
                    drill.alerts.append(body["text"])
                self._answer(200 if drill.hook_works else 500, {})

            def _answer(self, status, body):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.backups = root / "backups"
        self.backups.mkdir()
        (self.backups / "last-complete").touch()
        self.unit, self.facts = root / "unit", root / "facts"
        self.unit.write_text("inactive")
        self.facts.write_text("{}")
        tools = root / "tools"
        tools.mkdir()
        for name, body in {"systemctl": f"cat {self.unit}", "ops": f'echo "$@" > {root}/asked; cat {self.facts}'}.items():
            (tools / name).write_text(f"#!/bin/sh\n{body}\n")
            (tools / name).chmod(0o755)
        address = f"http://127.0.0.1:{self.server.server_port}"
        self.env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "HMS_HEALTH_URL": address, "HMS_ALERT_WEBHOOK": address,
                    "HMS_ALERT_CONTACT": "Person On Call", "HMS_BACKUP_DIR": str(self.backups), "HMS_PYTHON": str(tools / "ops"),
                    "HMS_STATE_DIR": str(root / "state"), "HMS_DISK_MAX_PERCENT": "101"}

    def check(self, *args, **changes) -> tuple[int, list[str]]:
        self.alerts.clear()
        run = subprocess.run([str(REPO / "infra/monitoring/hms-healthcheck.sh"), *args], env={**self.env, **changes},
                             capture_output=True, text=True, timeout=60)
        self.said = run.stderr
        return run.returncode, list(self.alerts)

    def later(self, minutes: int):
        state = self.root / "state/alerts.json"
        state.write_text(json.dumps({k: v - minutes * 60 if k != "dead_events" else v for k, v in json.loads(state.read_text()).items()}))


@pytest.fixture
def drill(tmp_path):
    drill = Drill(tmp_path)
    yield drill
    drill.server.shutdown()
    drill.server.server_close()


def test_a_stopped_worker_is_reported_once_then_again_and_when_it_is_over(drill):
    assert drill.check() == (0, [])
    drill.failing = ["worker"]
    code, [alert] = drill.check()
    assert code == 1 and "for Person On Call" in alert and "failing: worker" in alert
    assert drill.check() == (1, [])                        # two minutes later: known
    drill.later(31)
    assert len(drill.check()[1]) == 1                      # still down after half an hour
    drill.failing = None
    code, [alert] = drill.check()
    assert code == 0 and "ready again" in alert
    assert drill.check() == (0, [])


def test_a_failed_backup_is_reported_at_the_next_check(drill):
    drill.unit.write_text("failed")
    code, [alert] = drill.check()
    assert code == 1 and "the last backup failed" in alert
    drill.unit.write_text("activating")                    # the next one is running
    assert drill.check() == (1, [])
    drill.unit.write_text("inactive")
    assert "backups are complete again" in drill.check()[1][0]


def test_server_errors_are_reported_with_their_code(drill):
    example = {"kind": "IntegrityError[23505]", "where": "app/api/v1/queue.py:88", "route": "POST /api/v1/queue", "request_id": "abcdef12-3456"}
    drill.facts.write_text(json.dumps({"errors": 3, "examples": [example], "dead_events": 0, "oldest_event_minutes": 0, "failed_messages": 0}))
    _, [alert] = drill.check()
    assert "3 server error(s): IntegrityError[23505] at app/api/v1/queue.py:88 in POST /api/v1/queue, code abcdef12" in alert
    assert drill.check()[1] == []
    reported = json.loads((drill.root / "state/alerts.json").read_text())["errors"]
    assert str(reported) in (drill.root / "asked").read_text()      # the next alert counts from the last one
    drill.facts.write_text("{}")
    drill.later(31)
    assert drill.check() == (0, [])                        # an error is an event: nothing to call over


def test_jobs_messages_disk_and_a_check_that_cannot_run(drill):
    def facts(**changes):
        drill.facts.write_text(json.dumps({"errors": 0, "examples": [], "dead_events": 0, "oldest_event_minutes": 0, "failed_messages": 0, **changes}))
    facts(dead_events=2, oldest_event_minutes=12.4, failed_messages=5)
    _, [alert] = drill.check()
    assert "2 job(s) given up" in alert and "waited 12 minutes" in alert and "5 patient messages failed" in alert
    facts(dead_events=2)
    drill.later(31)
    _, [alert] = drill.check()
    assert "the worker has caught up" in alert and "given up" not in alert            # the two are known
    facts(dead_events=3, failed_messages=4)
    assert "1 job(s) given up" in drill.check()[1][0]
    assert "% full" in drill.check(HMS_DISK_MAX_PERCENT="0")[1][0]
    drill.facts.write_text("no answer")
    assert "could not be checked" in drill.check()[1][0]


def test_an_alert_that_was_not_delivered_is_sent_again_and_the_test_alert_works(drill):
    drill.failing, drill.hook_works = ["redis"], False
    assert drill.check() == (1, []) and "could not be sent" in drill.said and "127.0.0.1" not in drill.said
    drill.hook_works = True
    assert len(drill.check()[1]) == 1
    code, [alert] = drill.check("--test")
    assert code == 0 and "test alert" in alert
    assert "nobody was told" in (drill.check("--test", HMS_ALERT_WEBHOOK="") and drill.said)
