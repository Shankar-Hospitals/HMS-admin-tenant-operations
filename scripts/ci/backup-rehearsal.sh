#!/usr/bin/env bash
# Backup and restore rehearsal (HMS-R019): back up a test database with documents, restore it into an empty
# database and an empty folder, and compare. Makes up its own documents; needs createdb rights.
#
#   REHEARSAL_URL=postgresql://user:pass@host:port/some_test_database scripts/ci/backup-rehearsal.sh
#
# The database must be migrated and its name must end in _test. Leaves nothing behind.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
source_url="${REHEARSAL_URL:?set REHEARSAL_URL}"
case "$source_url" in *_test) ;; *) echo "rehearsal: the database name must end in _test" >&2; exit 1 ;; esac
restored="hms_rehearsal_restore_check"
server="${source_url%/*}"
work="$(mktemp -d)"
finish() {
    PGOPTIONS="-c client_min_messages=warning" psql "$source_url" -qc "DROP SCHEMA IF EXISTS rehearsal CASCADE; DELETE FROM public.tenants WHERE schema_name = 'rehearsal'" || true
    psql "$source_url" -qc "DROP DATABASE IF EXISTS $restored" || true
    GNUPGHOME="$work/keys" gpgconf --kill all || true
    rm -rf "$work"
}
trap finish EXIT
fail() { echo "rehearsal: FAILED: $1" >&2; exit 1; }

# One made-up hospital with made-up documents in both upload folders.
mkdir -p "$work/up1/documents/invoice" "$work/up2/opinions" "$work/keys" "$work/offsite"
chmod 700 "$work/keys"
head -c 200000 /dev/urandom > "$work/up1/documents/invoice/a.pdf"
echo "made-up" > "$work/up2/opinions/b c.pdf"
sum_a="$(sha256sum "$work/up1/documents/invoice/a.pdf" | cut -d' ' -f1)"
sum_b="$(sha256sum "$work/up2/opinions/b c.pdf" | cut -d' ' -f1)"
psql "$source_url" -v ON_ERROR_STOP=1 -q <<SQL
CREATE SCHEMA rehearsal;
INSERT INTO public.tenants (id, hospital_name, schema_name, contact_email, display_token) VALUES (gen_random_uuid(), 'Rehearsal', 'rehearsal', 'rehearsal@example.com', gen_random_uuid());
CREATE TABLE rehearsal.patients AS SELECT generate_series(1, 5) AS id;
CREATE TABLE rehearsal.visits AS SELECT generate_series(1, 7) AS id;
CREATE TABLE rehearsal.invoices AS SELECT generate_series(1, 3) AS id;
CREATE TABLE rehearsal.document_versions AS SELECT 'invoice/a.pdf' AS storage_key, '$sum_a' AS checksum_sha256;
CREATE TABLE rehearsal.specialist_opinion_files AS SELECT 'b c.pdf' AS file_key, '$sum_b' AS sha256;
SQL
export GNUPGHOME="$work/keys"
# RSA as in docs/STANDALONE_DEPLOYMENT.md: gpg 2.4.8 cannot read its default kind of key back from an exported file.
gpg --batch --quiet --passphrase '' --quick-generate-key "HMS backup rehearsal" rsa3072 encr,sign never
gpg --batch --armor --export > "$work/public.asc"
gpg --batch --armor --export-secret-keys > "$work/private.asc"
unset GNUPGHOME

backup() {
    HMS_DATABASE_URL="$source_url" HMS_BACKUP_DIR="$work/backups" HMS_BACKUP_REMOTE="rsync:$work/offsite" \
        HMS_BACKUP_PUBLIC_KEY="$work/public.asc" HMS_BACKUP_UPLOADS="$work/up1:$work/up2" infra/backup/hms-backup.sh
}
backup
sleep 1
echo "second run" > "$work/up1/documents/invoice/c.pdf"
backup
[ "$(find "$work/offsite/files" -name '*.gpg' | wc -l)" = 3 ] || fail "each document must be stored once"
grep -rqa "made-up" "$work/offsite" && fail "a copy off the server is readable without the key"

# A clean server: an empty database and no uploads folder.
psql "$source_url" -qc "CREATE DATABASE $restored"
export HMS_RESTORE_DATABASE_URL="$server/$restored"
infra/backup/hms-restore.sh --from "$work/offsite" --uploads "$work/new/uploads" --key "$work/private.asc"
diff -r "$work/up1/documents" "$work/new/uploads/documents" && diff -r "$work/up2/opinions" "$work/new/uploads/opinions" ||
    fail "the restored documents differ"
if infra/backup/hms-restore.sh --from "$work/offsite" --uploads "$work/new2" --key "$work/private.asc" 2>/dev/null; then
    fail "a database in use must be refused"
fi
infra/backup/hms-restore-check.sh --offsite "$work/offsite" --key "$work/private.asc"
echo "rehearsal: OK"
