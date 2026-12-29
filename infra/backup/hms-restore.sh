#!/usr/bin/env bash
# Restore HMS on a clean server from the off-server backup (HMS-R019).
#
#   infra/backup/hms-restore.sh --from FOLDER --uploads FOLDER [--backup hms-YYYYmmdd-HHMMSS] [--key FILE]
#
#   --from      a copy of the off-server target, fetched back (it holds recent/, daily/ and files/)
#   --uploads   where the documents go; must be empty or not exist
#   --backup    which backup (default: the newest)
#   --key       the gpg private key file; leave it out when the key is already in your gpg keyring
#   HMS_RESTORE_DATABASE_URL   postgresql://...  the database to fill. It must be EMPTY: this script never
#                              overwrites anything.
#
# Checks every checksum, compares the documents with the database, and prints how long it took and how old the
# backup was. Exit 4: everything in the backup was restored, but the database names documents that were already
# missing or damaged on the old server.
set -euo pipefail
umask 077
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
from="" uploads="" name="" key=""
while [ $# -gt 0 ]; do
    case "$1" in
        --from) from="${2:?}" ;; --uploads) uploads="${2:?}" ;; --backup) name="${2:?}" ;; --key) key="${2:?}" ;;
        *) echo "restore: unknown option $1" >&2; exit 1 ;;
    esac
    shift 2
done
[ -n "$from" ] && [ -n "$uploads" ] || { echo "restore: --from and --uploads are needed" >&2; exit 1; }
target="${HMS_RESTORE_DATABASE_URL:?set HMS_RESTORE_DATABASE_URL to the empty database to fill}"
sql() { psql "$target" -v ON_ERROR_STOP=1 -qAt "$@"; }

tables="$(sql -c "SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog', 'information_schema')")"
[ "$tables" = 0 ] || { echo "restore: the database is not empty; nothing was changed" >&2; exit 1; }
if [ -e "$uploads" ] && [ -n "$(ls -A "$uploads")" ]; then
    echo "restore: the uploads folder is not empty; nothing was changed" >&2; exit 1
fi

# The newest backup of which both halves have arrived, or the one asked for.
folder=""
while IFS=/ read -r place candidate; do
    candidate="${candidate%.files.gpg}"
    if [ -f "$from/$place/$candidate.dump.gpg" ] && { [ -z "$name" ] || [ "$name" = "$candidate" ]; }; then
        folder="$from/$place" name="$candidate"; break
    fi
done < <(cd "$from" && find recent daily -name 'hms-*.files.gpg' -printf '%H/%f\n' 2>/dev/null | sort -t/ -k2,2r -k1,1r)
[ -n "$folder" ] || { echo "restore: no complete backup found in $from" >&2; exit 1; }

began=$(date +%s)
mkdir -p "$(dirname "$uploads")"
work="$(mktemp -d "$(dirname "$uploads")/.hms-restore-XXXXXX")"
trap 'rm -rf "$work"' EXIT
if [ -n "$key" ]; then
    export GNUPGHOME="$work/gnupg"
    mkdir -m 700 "$GNUPGHOME"
    trap 'gpgconf --kill all >/dev/null 2>&1 || true; rm -rf "$work"' EXIT
    gpg --batch --quiet --import "$key"
fi

echo "restore: using $name"
gpg --quiet --output "$work/list" --decrypt "$folder/$name.files.gpg"
gpg --quiet --output "$work/dump" --decrypt "$folder/$name.dump.gpg"
expected="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["dump_sha256"])' "$work/list")"
echo "$expected  $work/dump" | sha256sum --check --quiet
pg_restore --no-owner --exit-on-error --dbname="$target" < "$work/dump"
echo "restore: database restored, version $(sql -c 'SELECT version_num FROM public.alembic_version')"
python3 "$here/hms_files.py" restore --list "$work/list" --store "$from/files" --dest "$uploads"

# Every document the database names, with the checksum it recorded (pictures have none).
result=0
for tenant in $(sql -c "SELECT schema_name FROM public.tenants ORDER BY schema_name"); do
    for source in "document_versions|documents|storage_key|checksum_sha256" "consent_forms|consents|signed_file_key|signed_file_sha256" \
                  "specialist_opinion_files|opinions|file_key|sha256" "lab_report_files|lab-reports|file_key|sha256" "patient_pictures|patient-pictures|storage_key|''"; do
        IFS='|' read -r table place column sum <<< "$source"
        [ "$(sql -c "SELECT to_regclass('\"$tenant\".$table') IS NOT NULL")" = t ] || continue
        sql -F $'\t' -c "SELECT '$place/' || $column, coalesce($sum, '') FROM \"$tenant\".$table WHERE $column IS NOT NULL"
    done
done > "$work/named"
python3 "$here/hms_files.py" check --dest "$uploads" < "$work/named" || result=4

ended=$(date +%s)
made="$(date -u -d "$(echo "${name#hms-}" | sed -E 's/(....)(..)(..)-(..)(..)(..)/\1-\2-\3 \4:\5:\6/')" +%s)"
echo "restore: took $((ended - began)) seconds; the backup was $(( (began - made) / 60 )) minutes old"
exit "$result"
