#!/usr/bin/env bash
# HMS checks and alerts, run every two minutes by hms-healthcheck.timer. The work is in hms_healthcheck.py.
# `hms-healthcheck.sh --test` sends a test alert.
exec python3 "$(dirname "${BASH_SOURCE[0]}")/hms_healthcheck.py" "$@"
