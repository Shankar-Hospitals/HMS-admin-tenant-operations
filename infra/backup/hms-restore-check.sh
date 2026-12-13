#!/usr/bin/env bash
# HMS restore test (A-23): restore a dump into a DISPOSABLE database and check it.
#
#   infra/backup/hms-restore-check.sh [dump-file]      # default: newest dump in HMS_BACKUP_DIR
#
# HMS_RESTORE_DATABASE_URL must point at an empty, disposable database (default name hms_restore_check),
# created once by the DBA:  sudo -u postgres createdb -O hms_user hms_restore_check
# The script refuses any database whose name is not *_restore_check, so it can never touch hms or hms_test.
# Checks: the dump's checksum, pg_restore without errors, alembic version present, every tenant schema has
# its core tables, and row counts per tenant (printed, no patient data). Leaves the database empty again.
set -euo pipefail

BACKUP_DIR="${HMS_BACKUP_DIR:-/var/backups/hms}"
dump="${1:-$(ls -1t "$BACKUP_DIR"/hms-*.dump 2>/dev/null | head -1)}"
[ -n "$dump" ] && [ -f "$dump" ] || { echo "restore-check: no dump found" >&2; exit 1; }
target="${HMS_RESTORE_DATABASE_URL:?set HMS_RESTORE_DATABASE_URL to the disposable restore database}"
dbname="${target##*/}"; dbname="${dbname%%\?*}"
case "$dbname" in *_restore_check) ;; *) echo "restore-check: refusing database '$dbname'" >&2; exit 1 ;; esac

if [ -f "$dump.sha256" ]; then ( cd "$(dirname "$dump")" && sha256sum --check --quiet "$(basename "$dump").sha256" ); fi

psql() { command psql "$target" -v ON_ERROR_STOP=1 -qAt "$@"; }
reset_db() {
    psql -c "DO \$\$ DECLARE s text; BEGIN
      FOR s IN SELECT nspname FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname <> 'information_schema' AND nspname <> 'public'
      LOOP EXECUTE format('DROP SCHEMA %I CASCADE', s); END LOOP;
      EXECUTE 'DROP SCHEMA public CASCADE'; EXECUTE 'CREATE SCHEMA public'; END \$\$;"
}

start=$(date +%s)
reset_db
pg_restore --no-owner --exit-on-error --dbname="$target" "$dump"
echo "restore-check: restored $(basename "$dump") in $(( $(date +%s) - start ))s"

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
echo "restore-check: OK"
