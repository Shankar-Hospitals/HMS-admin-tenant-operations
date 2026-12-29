#!/usr/bin/env bash
# HMS restore test (A-23): restore a dump into a DISPOSABLE database and check it.
#
#   infra/backup/hms-restore-check.sh [dump-file]      # default: newest dump in HMS_BACKUP_DIR; database only
#   infra/backup/hms-restore-check.sh --offsite FOLDER [--backup NAME] [--key FILE]
#                                     # database and documents, from a copy of the off-server target (HMS-R019)
#
# HMS_RESTORE_DATABASE_URL must point at an empty, disposable database (default name hms_restore_check),
# created once by the DBA:  sudo -u postgres createdb -O hms_user hms_restore_check
# The script refuses any database whose name is not *_restore_check, so it can never touch hms or hms_test.
# Checks: the dump's checksum, pg_restore without errors, alembic version present, every tenant schema has
# its core tables, and row counts per tenant (printed, no patient data). Leaves the database empty again,
# and deletes the documents it restored.
set -euo pipefail

BACKUP_DIR="${HMS_BACKUP_DIR:-/var/backups/hms}"
offsite=()
if [ "${1:-}" = "--offsite" ]; then offsite=(--from "${2:?--offsite needs a folder}" "${@:3}"); shift $#; fi
dump="${1:-$(find "$BACKUP_DIR" -maxdepth 1 -name 'hms-*.dump' 2>/dev/null | sort | tail -1 || true)}"
[ "${#offsite[@]}" -gt 0 ] || { [ -n "$dump" ] && [ -f "$dump" ]; } || { echo "restore-check: no dump found" >&2; exit 1; }
target="${HMS_RESTORE_DATABASE_URL:?set HMS_RESTORE_DATABASE_URL to the disposable restore database}"
dbname="${target##*/}"; dbname="${dbname%%\?*}"
case "$dbname" in *_restore_check) ;; *) echo "restore-check: refusing database '$dbname'" >&2; exit 1 ;; esac

if [ "${#offsite[@]}" = 0 ] && [ -f "$dump.sha256" ]; then ( cd "$(dirname "$dump")" && sha256sum --check --quiet "$(basename "$dump").sha256" ); fi

psql() { command psql "$target" -v ON_ERROR_STOP=1 -qAt "$@"; }
reset_db() {
    PGOPTIONS='-c client_min_messages=warning' psql -c "DO \$\$ DECLARE s text; BEGIN
      FOR s IN SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname <> 'information_schema' AND nspname <> 'public'
      LOOP EXECUTE format('DROP SCHEMA %I CASCADE', s); END LOOP;
      EXECUTE 'DROP SCHEMA public CASCADE'; EXECUTE 'CREATE SCHEMA public'; END \$\$;"
}

start=$(date +%s)
reset_db
result=0
if [ "${#offsite[@]}" -gt 0 ]; then
    scratch="$(mktemp -d "${TMPDIR:-/var/tmp}/hms-restore-check-XXXXXX")"
    trap 'rm -rf "$scratch"' EXIT
    "$(dirname "${BASH_SOURCE[0]}")/hms-restore.sh" "${offsite[@]}" --uploads "$scratch/uploads" || result=$?
    [ "$result" = 0 ] || [ "$result" = 4 ] || exit "$result"
else
    pg_restore --no-owner --exit-on-error --dbname="$target" < "$dump"
    echo "restore-check: restored $(basename "$dump") in $(( $(date +%s) - start ))s"
fi

echo "restore-check: alembic version $(psql -c 'SELECT version_num FROM public.alembic_version')"
tenants=$(psql -c "SELECT schema_name FROM public.tenants ORDER BY schema_name")
[ -n "$tenants" ] || { echo "restore-check: no tenants in the dump" >&2; exit 1; }
for t in $tenants; do
    counts=$(psql -c "SELECT (SELECT count(*) FROM \"$t\".patients) || ' patients, ' ||
                             (SELECT count(*) FROM \"$t\".visits) || ' visits, ' ||
                             (SELECT count(*) FROM \"$t\".invoices) || ' invoices'")
    echo "restore-check: $t: $counts"
done
reset_db
[ "$result" = 0 ] || { echo "restore-check: documents are missing, see above" >&2; exit "$result"; }
echo "restore-check: OK"
