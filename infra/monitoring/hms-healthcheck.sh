#!/usr/bin/env bash
# HMS health check (A-23), run every few minutes by hms-healthcheck.timer.
# Calls /health/ready (database, Redis, worker heartbeat). On failure it logs to the journal and, when
# HMS_ALERT_WEBHOOK is set, posts a short JSON message to it (Slack/Teams/Google Chat incoming webhook).
# It also fails when the last complete backup is older than HMS_BACKUP_MAX_AGE_MINUTES (default 60, 0 = do not look),
# whether the backup failed or never ran (HMS-R019). It looks once the backup folder exists.
set -uo pipefail
url="${HMS_HEALTH_URL:-http://127.0.0.1:8100/health/ready}"
problems=()
body="$(curl -fsS --max-time 10 "$url" 2>&1)" || problems+=("${body:0:300}")

backup_dir="${HMS_BACKUP_DIR:-/var/backups/hms}"
max_age="${HMS_BACKUP_MAX_AGE_MINUTES:-60}"
if [ "$max_age" -gt 0 ] && [ -d "$backup_dir" ] && [ -z "$(find "$backup_dir/last-complete" -mmin -"$max_age" 2>/dev/null)" ]; then
    problems+=("no complete backup in the last $max_age minutes")
fi

if [ "${#problems[@]}" -eq 0 ]; then echo "health: ok"; exit 0; fi
msg="HMS health check failed on $(hostname): $(printf '%s; ' "${problems[@]}")"
echo "$msg" >&2
if [ -n "${HMS_ALERT_WEBHOOK:-}" ]; then
    curl -fsS --max-time 10 -H 'Content-Type: application/json' \
        -d "$(printf '{"text": %s}' "$(printf '%s' "$msg" | python3 -c 'import json,sys; print(json.dumps(sys.stdin.read()))')")" \
        "$HMS_ALERT_WEBHOOK" > /dev/null || echo "health: alert webhook failed" >&2
fi
exit 1
