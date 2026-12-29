"""``python -m app.ops_check`` - facts for the health check on the server (HMS-R027).

Prints one JSON object with counts, kinds of errors and places in the code; no patient data. It only reads.
``infra/monitoring/hms_healthcheck.py`` runs it every two minutes and decides who is told what.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timezone

from sqlalchemy import text

from app.core.error_log import ERRORS_KEY
from app.core.redis_client import get_redis


async def recent_errors(since: float) -> list[dict]:
    """Newest first. A request that was logged twice counts once."""
    found, seen = [], set()
    for raw in await get_redis().lrange(ERRORS_KEY, 0, -1):
        entry = json.loads(raw)
        if entry["at"] <= since:
            break
        if entry["request_id"] in seen:
            if entry["kind"] != "logged":           # the entry with the exception says more
                found = [entry if e["request_id"] == entry["request_id"] and e["kind"] == "logged" else e for e in found]
            continue
        if entry["request_id"]:
            seen.add(entry["request_id"])
        found.append(entry)
    return found


async def queues(messages_since: float, session_factory=None) -> dict:
    from app.worker.outbox_consumer import active_tenant_schemas
    if session_factory is None:
        from app.db.engine import AsyncSessionLocal as session_factory
    totals = {"dead_events": 0, "oldest_event_minutes": 0.0, "failed_messages": 0}
    since = datetime.fromtimestamp(messages_since, timezone.utc)
    for schema in await active_tenant_schemas(session_factory):
        async with session_factory() as session:
            row = (await session.execute(text(f"""
                SELECT (SELECT count(*) FROM "{schema}".outbox_events WHERE status = 'dead'),
                       (SELECT coalesce(extract(epoch FROM now() - min(available_at)) / 60, 0) FROM "{schema}".outbox_events
                         WHERE status = 'pending' AND available_at <= now()),
                       (SELECT count(*) FROM "{schema}".notifications WHERE status = 'failed' AND created_at > :since)
            """), {"since": since})).one()
        totals["dead_events"] += row[0]
        totals["oldest_event_minutes"] = max(totals["oldest_event_minutes"], round(float(row[1]), 1))
        totals["failed_messages"] += row[2]
    return totals


async def _facts(args) -> dict:
    errors = await recent_errors(args.errors_since)
    return {"errors": len(errors), "examples": errors[:3], **await queues(args.messages_since)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ops_check", description=__doc__)
    parser.add_argument("--errors-since", type=float, required=True, help="epoch seconds")
    parser.add_argument("--messages-since", type=float, required=True, help="epoch seconds")
    print(json.dumps(asyncio.run(_facts(parser.parse_args(argv)))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
