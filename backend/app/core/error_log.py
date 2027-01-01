"""Error log without patient data (HMS-R027).

An exception's own text often holds the values it failed on: a database error quotes the row, with name and phone number.
So the log gets the kind of error and where it happened, never its text. Errors are also kept for a day in a short Redis
list that ``app.ops_check`` reads for the alert to the on-call person; PostgreSQL and the journal do not depend on it.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import queue
import re
import sys
import time
import traceback
import uuid
from pathlib import Path

from app.core.config import settings

ERRORS_KEY = "hms:errors"
ERRORS_KEPT, ERRORS_TTL_SECONDS = 500, 24 * 3600
_BACKEND = str(Path(__file__).resolve().parents[2])
_PHONE = re.compile(r"(?<![\w-])(?:\+?91[ -]?)?[6-9]\d{9}(?![\w-])")
# An address can hold a search for a patient, a sign-in token (live updates) or a document link
_QUERY = re.compile(r"\?[^\s\"]+")
_DOCUMENT_LINK = re.compile(r"(/public/v1/documents/|/visit-feedback/)[^\s\"/?]+")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")

logger = logging.getLogger(__name__)


def _chain(exc: BaseException | None) -> list[BaseException]:
    found: list[BaseException] = []
    while exc is not None and exc not in found:
        found.append(exc)
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return found


def _kind(exc: BaseException) -> str:
    """The class, and for a database error its code and constraint: names from our own schema, not values."""
    orig = getattr(exc, "orig", None)
    facts = [value for source in (exc, orig, getattr(orig, "__cause__", None))
             for value in (getattr(source, "sqlstate", None), getattr(source, "constraint_name", None)) if isinstance(value, str)]
    return type(exc).__name__ + (f"[{' '.join(dict.fromkeys(facts))}]" if facts else "")


def _path(filename: str) -> str:
    if filename.startswith(_BACKEND + "/"):
        return filename[len(_BACKEND) + 1:]
    return filename.rsplit("/site-packages/", 1)[-1]


def where(exc: BaseException) -> str:
    """The last line of HMS's own code that was running."""
    frames = traceback.extract_tb(exc.__traceback__)
    own = [f for f in frames if _path(f.filename).startswith("app/")]
    frame = (own or frames or [None])[-1]
    return f"{_path(frame.filename)}:{frame.lineno}" if frame else "unknown"


def describe(exc: BaseException) -> str:
    lines = []
    for error in _chain(exc):
        lines.append(f"{_kind(error)} (text left out, it may hold patient data)")
        lines += [f"  {_path(f.filename)}:{f.lineno} in {f.name}" for f in traceback.extract_tb(error.__traceback__)]
    return "\n".join(lines)


def _address(text: str) -> str:
    return _DOCUMENT_LINK.sub(r"\1[link]", _QUERY.sub("?[left out]", text))


class _PlainAddresses(logging.Filter):
    """uvicorn's line for each request, and for each live connection."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(_address(a) if isinstance(a, str) else a for a in record.args)
        return True


class SafeFormatter(logging.Formatter):
    def formatException(self, ei) -> str:
        return describe(ei[1]) if ei and ei[1] is not None else ""

    def format(self, record: logging.LogRecord) -> str:
        cached, record.exc_text = record.exc_text, None     # another handler may have cached the full text
        try:
            return _PHONE.sub("[phone]", super().format(record))
        finally:
            record.exc_text = cached


class _Recorder(logging.handlers.QueueHandler):
    """Hands errors to a thread of their own, so that a request never waits for Redis here."""

    def __init__(self, source: str) -> None:
        super().__init__(queue.Queue(maxsize=1000))
        self.setLevel(logging.ERROR)
        self.source = source

    def prepare(self, record: logging.LogRecord) -> dict:
        exc = record.exc_info[1] if record.exc_info else None
        return {"at": time.time(), "source": self.source, "kind": _kind(exc) if exc else "logged",
                "where": where(exc) if exc else f"{_path(record.pathname)}:{record.lineno}",
                "route": getattr(record, "route", None), "request_id": getattr(record, "request_id", None)}

    def handleError(self, record) -> None:
        """A full queue drops the entry; the journal still has it."""


class _Listener(logging.handlers.QueueListener):
    def __init__(self, source_queue) -> None:
        super().__init__(source_queue)
        self._redis = None

    def handle(self, entry: dict) -> None:
        try:
            if self._redis is None:
                import redis
                self._redis = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=2, socket_connect_timeout=2)
            pipe = self._redis.pipeline()
            pipe.lpush(ERRORS_KEY, json.dumps(entry))
            pipe.ltrim(ERRORS_KEY, 0, ERRORS_KEPT - 1)
            pipe.expire(ERRORS_KEY, ERRORS_TTL_SECONDS)
            pipe.execute()
        except Exception:
            pass    # Redis being down has its own alert; logging it here would call this handler again


_ADDRESSES = _PlainAddresses()
_installed: tuple[logging.Handler, _Recorder, _Listener] | None = None


def start_error_log(source: str, level: int = logging.WARNING) -> None:
    """Send every log line of this process through the safe format and keep its errors for the alert."""
    global _installed
    if _installed is not None:
        return
    root = logging.getLogger()
    stream = logging.StreamHandler(sys.stderr)
    stream.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    recorder = _Recorder(source)
    root.addHandler(stream)
    root.addHandler(recorder)
    root.setLevel(level)
    logging.getLogger("httpx").setLevel(logging.WARNING)      # logs whole addresses, which can hold keys
    for name in ("uvicorn.access", "uvicorn.error"):
        logging.getLogger(name).addFilter(_ADDRESSES)
    server = logging.getLogger("uvicorn")                      # has handlers of its own and does not pass lines on
    for handler in server.handlers:
        handler.setFormatter(SafeFormatter("%(levelname)s: %(message)s"))
    server.addHandler(recorder)
    listener = _Listener(recorder.queue)
    listener.start()
    _installed = (stream, recorder, listener)


def stop_error_log() -> None:
    global _installed
    if _installed is None:
        return
    stream, recorder, listener = _installed
    _installed = None
    listener.stop()
    for name in ("uvicorn.access", "uvicorn.error"):
        logging.getLogger(name).removeFilter(_ADDRESSES)
    for name in (None, "uvicorn"):
        logging.getLogger(name).removeHandler(recorder)
    logging.getLogger().removeHandler(stream)


class RequestErrorMiddleware:
    """Outermost: gives each request an id, and turns an unexpected exception into a 500 that names it."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        given = next((v.decode("latin-1") for k, v in scope["headers"] if k == b"x-request-id"), "")
        request_id = given if _REQUEST_ID.match(given) else str(uuid.uuid4())
        # The audit log reads the id from the header, so both name the same request.
        scope = {**scope, "headers": [(k, v) for k, v in scope["headers"] if k != b"x-request-id"]
                 + [(b"x-request-id", request_id.encode())]}
        started = False

        async def send_with_id(message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message = {**message, "headers": [*message.get("headers", []), (b"x-request-id", request_id.encode())]}
                if message["status"] == 500:
                    self._log("request answered 500", scope, request_id)
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception as exc:
            self._log("request failed", scope, request_id, exc)
            if started:
                raise RuntimeError(f"response broken off, request_id={request_id}") from None
            body = json.dumps({"detail": f"HMS had a fault and could not finish this. Code for your administrator: {request_id[:8]}",
                               "request_id": request_id}).encode()
            await send({"type": "http.response.start", "status": 500, "headers": [
                (b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                (b"x-request-id", request_id.encode())]})
            await send({"type": "http.response.body", "body": body})

    @staticmethod
    def _log(text: str, scope, request_id: str, exc: Exception | None = None) -> None:
        # The route's pattern, not the address: an address can hold a document token or a search for a patient.
        route = f"{scope['method']} {getattr(scope.get('route'), 'path', None) or 'no route'}"
        logger.error("%s request_id=%s route=%s%s", text, request_id, route, f" at={where(exc)}" if exc else "",
                     exc_info=exc, extra={"route": route, "request_id": request_id})
