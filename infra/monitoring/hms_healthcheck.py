#!/usr/bin/env python3
"""HMS checks and alerts (A-23, HMS-R019, HMS-R027). Standard library only, so it works when HMS itself does not.

Looks at: the API, database, Redis and worker (/health/ready); the last backup; disk space; server errors; the worker's
queue; failed patient messages. A problem is reported once, again after HMS_ALERT_REPEAT_MINUTES while it lasts, and
once more when it is over. Exit code 1 while there is a problem. Alerts hold no patient data.

Settings, from /etc/hms/monitoring.env and backup.env:
  HMS_ALERT_WEBHOOK            incoming webhook of a chat (Slack, Teams, Google Chat); without it only the journal has it
  HMS_ALERT_CONTACT            the person on call, named in every alert
  HMS_ALERT_REPEAT_MINUTES     30
  HMS_BACKUP_MAX_AGE_MINUTES   60     0 = do not look at backups
  HMS_DISK_MAX_PERCENT         85
  HMS_WORKER_LAG_MINUTES       5      the oldest job still waiting
  HMS_FAILED_MESSAGES          5      patient messages failed in the last 15 minutes
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def number(name: str, default: int) -> int:
    return int(os.environ.get(name) or default)


BACKEND = Path(os.environ.get("HMS_BACKEND_DIR") or Path(__file__).resolve().parents[2] / "backend")
STATE = Path(os.environ.get("HMS_STATE_DIR") or os.environ.get("STATE_DIRECTORY") or "/var/lib/hms-monitoring") / "alerts.json"
BACKUPS = Path(os.environ.get("HMS_BACKUP_DIR") or "/var/backups/hms")
REPEAT = number("HMS_ALERT_REPEAT_MINUTES", 30) * 60


def readiness() -> str | None:
    url = os.environ.get("HMS_HEALTH_URL") or "http://127.0.0.1:8100/health/ready"
    try:
        with urllib.request.urlopen(url, timeout=10):
            return None
    except urllib.error.HTTPError as error:
        try:
            failing = json.load(error)["failing"]
        except (ValueError, KeyError, TypeError):
            return f"HMS answers with error {error.code}"
        return f"HMS is not ready, failing: {', '.join(failing)}"
    except OSError:
        return "HMS does not answer"


def backup(known: bool) -> str | None:
    max_age = number("HMS_BACKUP_MAX_AGE_MINUTES", 60)
    if not max_age or not BACKUPS.is_dir():
        return None
    try:
        state = subprocess.run(["systemctl", "is-failed", "hms-backup.service"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        state = "unknown"
    # While the next backup runs after a failed one, the failure still stands.
    if state == "failed" or (known and state == "activating"):
        return "the last backup failed (journalctl -u hms-backup)"
    done = BACKUPS / "last-complete"
    if not done.exists() or time.time() - done.stat().st_mtime > max_age * 60:
        return f"no complete backup in the last {max_age} minutes"
    return None


def disk() -> str | None:
    limit, full, seen = number("HMS_DISK_MAX_PERCENT", 85), [], set()
    for path in (Path("/"), BACKUPS, BACKEND.parent / "uploads", Path("/var/lib/postgresql")):
        if not path.exists() or path.stat().st_dev in seen:
            continue
        seen.add(path.stat().st_dev)
        usage = shutil.disk_usage(path)
        percent = round(100 * usage.used / (usage.used + usage.free))
        if percent >= limit:
            full.append(f"{path} is {percent}% full")
    return "; ".join(full) or None


def facts(errors_since: float, messages_since: float) -> dict | None:
    """What only the database and Redis know. None when it cannot be asked."""
    command = [str(BACKEND / ".venv/bin/python"), "-m", "app.ops_check", "--errors-since", str(errors_since), "--messages-since", str(messages_since)]
    if os.environ.get("HMS_PYTHON"):
        command[0] = os.environ["HMS_PYTHON"]
    try:
        run = subprocess.run(command, cwd=BACKEND, capture_output=True, text=True, timeout=60)
        return json.loads(run.stdout.splitlines()[-1]) if run.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        return None


def look(state: dict, now: float) -> tuple[dict[str, str], dict]:
    """Problems by name, and the facts they came from."""
    problems = {"ready": readiness(), "backup": backup("backup" in state), "disk": disk()}
    last = state.get("errors", 0)
    found = facts(max(last, now - max(REPEAT, 1800)), max(state.get("messages", 0), now - 900))
    if found is None:
        if not problems["ready"]:       # otherwise the reason is known already
            problems["check"] = "server errors and the worker's queue could not be checked"
        found = {}
    if found.get("errors"):
        examples = "; ".join(f"{e['kind']} at {e['where']}" + (f" in {e['route']}" if e.get("route") else "")
                             + (f", code {e['request_id'][:8]}" if e.get("request_id") else "") for e in found["examples"])
        problems["errors"] = f"{found['errors']} server error(s): {examples}"
    if found.get("dead_events", 0) > state.get("dead_events", 0):
        problems["dead"] = f"{found['dead_events'] - state.get('dead_events', 0)} job(s) given up after all retries (runbook, section 6)"
    if found.get("oldest_event_minutes", 0) >= number("HMS_WORKER_LAG_MINUTES", 5):
        problems["lag"] = f"the worker is behind: a job has waited {found['oldest_event_minutes']:.0f} minutes"
    if found.get("failed_messages", 0) >= number("HMS_FAILED_MESSAGES", 5):
        problems["messages"] = f"{found['failed_messages']} patient messages failed (see Message Templates in HMS)"
    return {name: text for name, text in problems.items() if text}, found


def send(text: str) -> bool:
    contact = os.environ.get("HMS_ALERT_CONTACT")
    message = f"HMS on {socket.gethostname()}{f', for {contact}' if contact else ''}: {text}"
    print(message, file=sys.stderr)
    webhook = os.environ.get("HMS_ALERT_WEBHOOK")
    if not webhook:
        print("health: nobody was told, HMS_ALERT_WEBHOOK is not set", file=sys.stderr)
        return True
    request = urllib.request.Request(webhook, json.dumps({"text": message}).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=10):
            return True
    except (OSError, ValueError) as error:
        print(f"health: the alert could not be sent ({type(error).__name__})", file=sys.stderr)   # never the address
        return False


# These last until they are repaired; the others are single events, which are never "over".
LASTING = {"ready": "HMS is ready again", "backup": "backups are complete again", "disk": "disk space is enough again",
           "lag": "the worker has caught up", "check": "errors and the queue can be checked again"}


def main() -> int:
    if "--test" in sys.argv:
        return 0 if send("this is a test alert, nothing is wrong") else 1
    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        state = {}
    now = time.time()
    problems, found = look(state, now)
    new = [name for name in problems if now - state.get(name, 0) >= REPEAT]
    # "lag" is unknown, not over, when the queue could not be checked
    over = [name for name in LASTING if name in state and name not in problems and (name != "lag" or found)]
    if (new or over) and send(". ".join([problems[name] for name in new] + [LASTING[name] for name in over])):
        state.update({name: now for name in new})
        for name in over:
            del state[name]
        if "dead" in new:
            state["dead_events"] = found["dead_events"]
    if "dead_events" in found:
        state["dead_events"] = min(state.get("dead_events", 0), found["dead_events"])      # some were repaired
    STATE.parent.mkdir(parents=True, exist_ok=True)
    unfinished = STATE.with_suffix(".new")
    unfinished.write_text(json.dumps(state))
    unfinished.replace(STATE)
    if not problems:
        print("health: ok")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
