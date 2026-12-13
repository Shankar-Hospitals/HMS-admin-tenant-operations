#!/usr/bin/env bash
# HMS health check (A-23), run every few minutes by hms-healthcheck.timer.
# Calls /health/ready (database, Redis, worker heartbeat). On failure it logs to the journal and, when
# HMS_ALERT_WEBHOOK is set, posts a short JSON message to it (Slack/Teams/Google Chat incoming webhook).
set -uo pipefail
url="${HMS_HEALTH_URL:-http://127.0.0.1:8100/health/ready}"
body="$(curl -fsS --max-time 10 "$url" 2>&1)"; rc=$?
if [ $rc -eq 0 ]; then echo "health: ok"; exit 0; fi
msg="HMS health check failed on $(hostname): ${body:0:300}"
echo "$msg" >&2
if [ -n "${HMS_ALERT_WEBHOOK:-}" ]; then
    curl -fsS --max-time 10 -H 'Content-Type: application/json' \
        -d "$(printf '{"text": %s}' "$(printf '%s' "$msg" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')")" \
        "$HMS_ALERT_WEBHOOK" > /dev/null || echo "health: alert webhook failed" >&2
fi
exit 1
