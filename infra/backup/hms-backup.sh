#!/usr/bin/env bash
# HMS backup (A-23, HMS-R019): the database and every uploaded or generated document, encrypted and copied off
# the server. hms-backup.timer runs it every 15 minutes, so at most about 15 minutes of work can be lost.
#
# Configuration (environment, or /etc/hms/backup.env loaded by the systemd unit):
#   HMS_DATABASE_URL        postgresql://user:pass@host:5432/hms   (no "+asyncpg"); default: read from backend/.env
#   HMS_BACKUP_DIR          local folder                            (default /var/backups/hms)
#   HMS_BACKUP_KEEP_HOURS   how long every backup is kept           (default 24)
#   HMS_BACKUP_KEEP_DAYS    how long the first of each day is kept on this server (default 14)
#   HMS_BACKUP_REMOTE       off-server target. One of:
#                             rsync:user@host:/path      (rsync over SSH; key-based login)
#                             rclone:remote:bucket/path  (any rclone remote: S3, B2, Google Drive, ...)
#   HMS_BACKUP_PUBLIC_KEY   gpg public key file. Only the holder of the private key can read the copies;
#                           the private key must never be on this server.
#   HMS_BACKUP_UPLOADS      upload folders, separated by ":" (default: every one HMS may have used)
#
# On this server:   hms-<UTC time>.dump + .sha256, for a quick restore of the database.
# Off the server:   recent/ and daily/  hms-<UTC time>.dump.gpg (database) and .files.gpg (list of documents)
#                   files/              each document once, named by its checksum. Never deleted by this script.
# Nothing in daily/ or files/ is ever deleted off the server, so losing this server cannot empty the copies.
#
# Exit: 0 complete; 2 no HMS_BACKUP_REMOTE (local dump only); 3 no key, nothing sent; 1 any other failure.
# hms-healthcheck.sh raises an alert when the last complete backup is too old.
# The integration master key is NOT included on purpose (see docs/STANDALONE_DEPLOYMENT.md).
# Never prints the database URL, credentials or file names.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HMS_ROOT="${HMS_ROOT:-/app/HMS}"
BACKUP_DIR="${HMS_BACKUP_DIR:-/var/backups/hms}"
KEEP_HOURS="${HMS_BACKUP_KEEP_HOURS:-24}"
KEEP_DAYS="${HMS_BACKUP_KEEP_DAYS:-14}"
REMOTE="${HMS_BACKUP_REMOTE:-}"
KEY="${HMS_BACKUP_PUBLIC_KEY:-}"

if [ -z "${HMS_DATABASE_URL:-}" ]; then
    raw="$(grep -E '^DATABASE_URL=' "$HMS_ROOT/backend/.env" | cut -d= -f2-)"
    HMS_DATABASE_URL="${raw/+asyncpg/}"
fi

umask 077
mkdir -p "$BACKUP_DIR"
exec 9> "$BACKUP_DIR/.lock"
flock --wait 600 9 || { echo "backup: another backup is still running" >&2; exit 1; }

stamp="$(date -u +%Y%m%d-%H%M%S)"
name="hms-$stamp"
file="$BACKUP_DIR/$name.dump"

# Deletes what is past its time in one folder: everything after KEEP_HOURS except the first of each day, and that
# one after KEEP_DAYS.
prune() {
    local previous="" path day
    while IFS= read -r path; do
        day="$(basename "$path" | cut -c5-12)"
        if [ "$day" = "$previous" ]; then
            find "$path" "$path.sha256" -mmin +"$((KEEP_HOURS * 60))" -delete 2>/dev/null || true
        else
            find "$path" "$path.sha256" -mmin +"$((KEEP_DAYS * 1440))" -delete 2>/dev/null || true
        fi
        previous="$day"
    done < <(find "$1" -maxdepth 1 -name "hms-*$2" | sort)
}

echo "backup: dumping the database"
rm -f "$BACKUP_DIR"/hms-*.partial
pg_dump --format=custom --compress=6 --no-owner "$HMS_DATABASE_URL" > "$file.partial"
pg_restore --list < "$file.partial" > /dev/null          # the archive is readable
mv "$file.partial" "$file"
( cd "$BACKUP_DIR" && sha256sum "$name.dump" > "$name.dump.sha256" )
echo "backup: $(du -h "$file" | cut -f1) written"
prune "$BACKUP_DIR" .dump

if [ -z "$REMOTE" ]; then
    echo "backup: WARNING no HMS_BACKUP_REMOTE set; the database dump is on this server only, documents are not backed up" >&2
    exit 2
fi
case "$REMOTE" in rsync:?*|rclone:?*) ;; *) echo "backup: unknown HMS_BACKUP_REMOTE scheme" >&2; exit 1 ;; esac
if [ -z "$KEY" ] || [ ! -r "$KEY" ]; then
    echo "backup: HMS_BACKUP_PUBLIC_KEY is not a readable file; patient data is not sent unencrypted" >&2
    exit 3
fi

# The documents come after the dump: a row in the dump always has its file by now.
# HMS has two rules for finding its upload folder, so every folder that exists is taken.
if [ -n "${HMS_BACKUP_UPLOADS:-}" ]; then
    IFS=: read -r -a folders <<< "$HMS_BACKUP_UPLOADS"
else
    folders=()
    for folder in /app/uploads "$HMS_ROOT/uploads"; do [ -d "$folder" ] && folders+=("$folder"); done
fi
[ "${#folders[@]}" -gt 0 ] || { echo "backup: no upload folder found; set HMS_BACKUP_UPLOADS" >&2; exit 1; }
roots=()
for folder in "${folders[@]}"; do
    [ -d "$folder" ] || { echo "backup: an upload folder in HMS_BACKUP_UPLOADS does not exist" >&2; exit 1; }
    roots+=(--root "$folder")
done

out="$BACKUP_DIR/offsite"
mkdir -p "$out/recent" "$out/daily" "$out/files"
rm -rf "$BACKUP_DIR/.gnupg" "$out"/.staging-*
export GNUPGHOME="$BACKUP_DIR/.gnupg"
mkdir -m 700 "$GNUPGHOME"

python3 "$here/hms_files.py" snapshot "${roots[@]}" --store "$out/files" --index "$BACKUP_DIR/.files-index" \
    --key "$KEY" --dump-sha256 "$(cut -d' ' -f1 "$file.sha256")" --list "$out/recent/$name.files.gpg"
gpg --batch --yes --quiet --trust-model always --recipient-file "$KEY" \
    --output "$out/recent/$name.dump.gpg" --encrypt "$file"

if ! compgen -G "$out/daily/hms-${stamp%-*}-*.dump.gpg" > /dev/null; then
    cp "$out/recent/$name.files.gpg" "$out/recent/$name.dump.gpg" "$out/daily/"
fi
find "$out/recent" -type f -mmin +"$((KEEP_HOURS * 60))" -delete
find "$out/daily" -type f -mmin +"$((KEEP_DAYS * 1440))" -delete

# Documents first, so a list that has arrived never names a document that has not.
case "$REMOTE" in
    rsync:*)
        target="${REMOTE#rsync:}"
        ( cd "$out" && rsync -aR --partial files "$target/" && rsync -aR --partial daily "$target/" &&
          rsync -aR --partial --delete recent "$target/" ) ;;
    rclone:*)
        target="${REMOTE#rclone:}"
        rclone copy "$out/files" "$target/files" && rclone copy "$out/daily" "$target/daily" &&
            rclone sync "$out/recent" "$target/recent" ;;
esac
touch "$BACKUP_DIR/last-complete"
echo "backup: complete, copied off the server"
