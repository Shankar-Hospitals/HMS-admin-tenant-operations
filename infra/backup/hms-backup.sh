#!/usr/bin/env bash
# HMS nightly backup (A-23): pg_dump of the HMS database, kept locally and copied off the server.
#
# Configuration (environment, or /etc/hms/backup.env loaded by the systemd unit):
#   HMS_DATABASE_URL     postgresql://user:pass@host:5432/hms   (no "+asyncpg"); default: read from backend/.env
#   HMS_BACKUP_DIR       local directory for dumps                (default /var/backups/hms)
#   HMS_BACKUP_KEEP_DAYS local retention in days                  (default 14)
#   HMS_BACKUP_REMOTE    off-server target. One of:
#                          rsync:user@host:/path      (rsync over SSH; key-based login)
#                          rclone:remote:bucket/path  (any rclone remote: S3, B2, Google Drive, ...)
#                        Empty = local only (the run then exits 2 so monitoring flags it).
#
# Output: hms-YYYYmmdd-HHMMSS.dump (custom format, restorable with pg_restore) + .sha256.
# The dump holds Aadhaar only encrypted; the integration master key is NOT copied with it on purpose
# (keep the key backed up separately; see docs/STANDALONE_DEPLOYMENT.md).
# Never prints the database URL or credentials.
set -euo pipefail

HMS_ROOT="${HMS_ROOT:-/app/HMS}"
BACKUP_DIR="${HMS_BACKUP_DIR:-/var/backups/hms}"
KEEP_DAYS="${HMS_BACKUP_KEEP_DAYS:-14}"
REMOTE="${HMS_BACKUP_REMOTE:-}"

if [ -z "${HMS_DATABASE_URL:-}" ]; then
    raw="$(grep -E '^DATABASE_URL=' "$HMS_ROOT/backend/.env" | cut -d= -f2-)"
    HMS_DATABASE_URL="${raw/+asyncpg/}"
fi

umask 077
mkdir -p "$BACKUP_DIR"
stamp="$(date -u +%Y%m%d-%H%M%S)"
file="$BACKUP_DIR/hms-$stamp.dump"

echo "backup: dumping to $file"
pg_dump --format=custom --compress=6 --no-owner --file="$file.partial" "$HMS_DATABASE_URL"
pg_restore --list "$file.partial" > /dev/null          # the archive is readable
mv "$file.partial" "$file"
( cd "$BACKUP_DIR" && sha256sum "$(basename "$file")" > "$(basename "$file").sha256" )
echo "backup: $(du -h "$file" | cut -f1) written"

find "$BACKUP_DIR" -maxdepth 1 -name 'hms-*.dump*' -mtime +"$KEEP_DAYS" -delete

case "$REMOTE" in
    rsync:*)
        rsync -a --partial "$file" "$file.sha256" "${REMOTE#rsync:}/"
        echo "backup: copied off-server (rsync)" ;;
    rclone:*)
        rclone copy "$file" "${REMOTE#rclone:}" && rclone copy "$file.sha256" "${REMOTE#rclone:}"
        echo "backup: copied off-server (rclone)" ;;
    "")
        echo "backup: WARNING no HMS_BACKUP_REMOTE set; the dump is on this server only" >&2
        exit 2 ;;
    *)
        echo "backup: unknown HMS_BACKUP_REMOTE scheme" >&2
        exit 1 ;;
esac
