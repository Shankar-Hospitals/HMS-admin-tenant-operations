# HMS standalone deployment (staging and production)

Task A-23. HMS runs **without Docker**: systemd services behind nginx, with native PostgreSQL and Redis, on a
server it shares with the insurance app. That app owns port 8000, its own nginx config and its own database.
Nothing here touches them. `docs/DEPLOYMENT.md` describes the older, optional Docker setup.

| Piece | Where | File in the repo |
| --- | --- | --- |
| API | uvicorn, 2 workers, `127.0.0.1:8100` | `infra/systemd/hms-api.service` |
| Worker (outbox, periodic jobs) | `python -m app.worker` | `infra/systemd/hms-worker.service` |
| Frontend | `frontend/dist` copied to `/var/www/hms` | built by `npm run build` |
| nginx site | its own `server` block for the HMS domain, HTTPS | `infra/nginx/hms-site.conf.example`, `infra/nginx/hms-proxy.conf` |
| Backup of the database and documents | every 15 minutes, encrypted, kept off the server | `infra/backup/hms-backup.sh`, `infra/systemd/hms-backup.{service,timer}` |
| Restore, and restore test | clean server, or a disposable database | `infra/backup/hms-restore.sh`, `infra/backup/hms-restore-check.sh` |
| Checks and alerts | every 2 minutes, alert to a named person | `infra/monitoring/hms-healthcheck.sh`, `infra/systemd/hms-healthcheck.{service,timer}` |

Adjust `User=` and the `/app/HMS` paths in the unit files if the server layout differs.

---

## 1. First install (once per environment)

Values to decide first:

- **HMS domain** (for example `hms.<hospital-domain>`), with its DNS A record pointing at this server.
- **Off-server backup target**: either an SSH host (`rsync:user@host:/path`) or an rclone remote
  (`rclone:remote:bucket/path`, which covers S3, Backblaze B2, Google Drive and others).
- **Alert webhook** (optional): a Slack, Teams or Google Chat incoming-webhook URL for failed health checks.

Steps:

1. **PostgreSQL and Redis.** Both run natively. The `hms` database is owned by `hms_user`. The DBA also creates
   the disposable restore database once: `sudo -u postgres createdb -O hms_user hms_restore_check`.
2. **Code and Python.** Clone the repository to `/app/HMS`. Then
   `cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
3. **Configuration.** Copy `.env.example` to `/app/HMS/.env` (symlinked as `backend/.env`) with `chmod 600`.
   For production set:
   - `ENVIRONMENT=production`, so the API docs are off.
   - A long random `SECRET_KEY`.
   - `DATABASE_URL` and `REDIS_URL`.
   - `PUBLIC_BASE_URL=https://<HMS domain>`.
   - `ALLOWED_ORIGINS=["https://<HMS domain>"]`. This must not include the localhost defaults.
   - `INTEGRATION_MASTER_KEY_FILE`, pointing at a `chmod 600` file outside the repository.
4. **Master key.** The integration master key encrypts vendor secrets and, since A-21, Aadhaar numbers. **Back it
   up separately from the database dumps**, for example in a password manager or a sealed envelope held by the
   hospital. A dump restored without the key loses every stored vendor credential and every Aadhaar number. The
   backup script never copies the key.
5. **Migrations.** Run `cd backend && .venv/bin/alembic upgrade head`. This migrates the public schema and then
   every tenant schema.
6. **Frontend.** Run `cd frontend && npm ci && npm run build`, then
   `sudo rsync -a --delete dist/ /var/www/hms/`.
7. **Services.**
   ```bash
   sudo cp infra/systemd/hms-api.service infra/systemd/hms-worker.service \
           infra/systemd/hms-backup.service infra/systemd/hms-backup.timer \
           infra/systemd/hms-healthcheck.service infra/systemd/hms-healthcheck.timer /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now hms-api hms-worker hms-backup.timer hms-healthcheck.timer
   curl -fsS http://127.0.0.1:8100/health/ready      # must print status ok
   ```
8. **nginx and HTTPS.** Replace `HMS_DOMAIN` in `infra/nginx/hms-site.conf.example`. Then:
   ```bash
   sudo cp infra/nginx/hms-proxy.conf infra/nginx/hms-headers.conf /etc/nginx/
   sudo cp infra/nginx/hms-site.conf.example /etc/nginx/sites-available/hms
   sudo ln -s /etc/nginx/sites-available/hms /etc/nginx/sites-enabled/hms
   ```
   For the first certificate, nginx can't load the 443 block yet. Enable only the port-80 block, run
   `sudo certbot certonly --webroot -w /var/www/certbot -d <HMS domain>`, then enable the whole file.
   Run `sudo nginx -t && sudo systemctl reload nginx`. `nginx -t` checks the insurance app's config too: if it
   fails, fix only the HMS file. Certbot's timer renews the certificate.

   **Sign-in limits (HMS-R025).** All staff behind the hospital's router share one internet address, so the limits in
   this file count for the whole hospital: 60 sign-ins at once and then one a second; 100 session renewals at once and
   then ten a second. Guessing one person's password is stopped by HMS itself, which locks the account
   (`LOGIN_MAX_FAILED_ATTEMPTS`). A server that already runs HMS needs the new file copied and nginx reloaded. If staff
   see "Too many sign-ins from this hospital", raise `burst` of `hms_auth`. `scripts/ci/signin-burst.sh` checks the file.

   **What pages may load (HMS-R055).** `hms-headers.conf` lets a page run HMS's own scripts and Razorpay's, nothing else.
   After installing it, take one Razorpay test payment: that window could not be tried without a real account. If
   something is refused, the browser's console says what; the file says how to only report instead of refuse.
9. **Backup and alert configuration.** First make the backup key **on another computer, not on this server**. The
   copies can be read only with the private key, so keep that file and its passphrase with the master key (step 4),
   in two places. If it is lost, no backup can be read.
   ```bash
   gpg --quick-generate-key "HMS backup" rsa3072 encr,sign never    # asks for a passphrase
   gpg --armor --export "HMS backup" > hms-backup-public.asc        # copy this one to /etc/hms/ on the server
   gpg --armor --export-secret-keys "HMS backup" > hms-backup-private.asc     # never on the server

   # prove that the saved file can read a backup, with an empty keyring:
   echo test | gpg --trust-model always --recipient-file hms-backup-public.asc --encrypt > test.gpg
   mkdir -m 700 /tmp/keytest && gpg --homedir /tmp/keytest --import hms-backup-private.asc
   gpg --homedir /tmp/keytest --decrypt test.gpg                    # must print: test
   gpgconf --homedir /tmp/keytest --kill all; rm -r /tmp/keytest test.gpg
   ```
   Use `rsa3072` as written. With gpg 2.4.8 (Ubuntu 26.04), a key of the default kind cannot be read back from its
   saved file ("Bad secret key"), so its backups could not be restored.
   Then create `/etc/hms/backup.env` (`chmod 600`, readable by the service user):
   ```
   HMS_BACKUP_REMOTE=rsync:backup@backup-host:/srv/hms     # or rclone:remote:bucket/hms
   HMS_BACKUP_PUBLIC_KEY=/etc/hms/hms-backup-public.asc
   HMS_BACKUP_KEEP_HOURS=24      # every 15-minute backup
   HMS_BACKUP_KEEP_DAYS=14       # the first of each day, on this server
   ```
   The service user needs `/var/backups/hms`: `sudo install -d -m 700 -o devuser /var/backups/hms`. `rsync` and
   `gpg` must be installed. The first run encrypts every existing document (about 40 seconds per 10,000).
   For alerts, create `/etc/hms/monitoring.env` (`chmod 600`) as section 5 describes.
   Run one backup by hand with `sudo systemctl start hms-backup`, check `journalctl -u hms-backup`, and confirm
   `recent/`, `daily/` and `files/` arrived on the target. Then do the restore test (section 4).

   **Coming from the nightly backup (before HMS-R019):** keep the old timer until the new script has made one complete
   backup and a restore test has passed, then copy the new unit files and run `sudo systemctl daemon-reload`.
   Without `HMS_BACKUP_PUBLIC_KEY` the new script sends nothing and fails with exit code 3.

## 2. Deploy a new version

Migrations run **before** the restart, never from a unit file.

```bash
cd /app/HMS
git fetch origin && git checkout <release tag or main commit>
sudo systemctl start hms-backup                               # fresh backup before migrating (wait for it to finish)
sudo systemctl stop hms-backup.timer                          # a backup and a migration would wait for each other
cd backend && .venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head && .venv/bin/alembic heads    # one head
cd ../frontend && npm ci && npm run build && sudo rsync -a --delete dist/ /var/www/hms/
sudo systemctl restart hms-api hms-worker
sudo systemctl start hms-backup.timer
curl -fsS http://127.0.0.1:8100/health/ready
```

Then do a smoke test in the browser: staff login, patient search, a walk-in registration, the doctor queue and a
bill. Note the deployed commit in the release log.

## 3. Rollback

1. **Code only** (no migration in the release): check out the previous commit, rebuild the frontend, and restart
   `hms-api` and `hms-worker`.
2. **With a migration**:
   - **Preferred:** restore the dump taken just before the deploy (section 4, into the real database during a
     maintenance window), then go back to the previous code.
   - **Downgrade only where it is safe.** Run `alembic downgrade <previous revision>` only where the runbook allows
     it. Never downgrade past **0099** on production. A downgrade of **0114** (A-21) decrypts Aadhaar back into a
     plain column and needs the master key.
3. After a rollback, run the health check and the smoke test, then tell the users to sign out and sign in again.

## 4. Backup and restore

### What is kept

| Where | What | How long |
| --- | --- | --- |
| This server, `/var/backups/hms/hms-*.dump` | database only, for a quick rollback | every one for 24 hours, the first of each day for 14 days |
| Off the server, `recent/` | database and list of documents, every 15 minutes | 24 hours |
| Off the server, `daily/` | the same, the first of each day (UTC) | until you delete it |
| Off the server, `files/` | each document once, named by its checksum | until you delete it |

Everything off the server is encrypted. HMS never deletes `daily/` or `files/` there, so a lost or attacked server
cannot empty them; watch their size. The integration master key is not in the backup (section 1, step 4).

**Loss window: about 15 minutes. Time to restore: record it in the table below.** These are the BD-10 targets
(15 minutes and 4 hours). Decrypting takes about 2.5 minutes per 10,000 documents, so 4 hours is enough for several
hundred thousand. The database is dumped in full each time instead of using PostgreSQL WAL archiving: WAL
covers the whole PostgreSQL server, so it would need a restart of, and would copy, the insurance app's database too. If one
dump starts to take more than about 5 minutes, move HMS to its own PostgreSQL and turn on WAL archiving there.

### Restore on a clean server

1. Do steps 1 to 4 of section 1 with an **empty** `hms` database and the saved master key. Do not run migrations and do
   not start the services.
2. Fetch the off-server folder, for example `rsync -a backup@backup-host:/srv/hms/ /srv/hms-fetched/`.
3. Bring the private key, restore, and remove the key again:
   ```bash
   export HMS_RESTORE_DATABASE_URL=postgresql://hms_user:...@localhost:5432/hms
   infra/backup/hms-restore.sh --from /srv/hms-fetched --uploads /app/HMS/uploads --key /path/hms-backup-private.asc
   ```
   Use `/app/uploads` instead if that folder exists on the new server, because HMS then reads documents from there.
   Add `--backup hms-YYYYmmdd-HHMMSS` for an older one. The script refuses a database or folder that is not empty.
4. Check out the HMS version that was running, run `alembic upgrade head`, then continue with section 1 from step 6.

The script checks every file, compares the documents with the database, and prints how long it took and how old the
backup was. Exit code 4 means everything in the backup came back, but the database names documents that were
already missing on the old server.

### Restore test

This proves that the backups can be used. Run it after the first install, then once a month, and after any change
to the backup setup. Do it on another machine where possible, because it needs the private key.

```bash
export HMS_RESTORE_DATABASE_URL=postgresql://hms_user:...@localhost:5432/hms_restore_check
infra/backup/hms-restore-check.sh --offsite /srv/hms-fetched --key /path/hms-backup-private.asc   # everything
infra/backup/hms-restore-check.sh                  # only the newest local database dump
```

The script refuses any database whose name doesn't end in `_restore_check`, so it can never touch `hms` or
`hms_test`. It does the full restore above, checks that the Alembic version and each tenant's core tables are
present, prints row counts per tenant (no patient data), then empties the database and deletes the documents.

Record each run below, with the time and the age of the backup that the script prints. The acceptance of A-23 and HMS-R019 needs at least one run from a copy fetched back from the off-server
target.

| Date | Environment | Dump (file, size) | Source (local / off-server) | Result, time taken, age of the backup | By |
| --- | --- | --- | --- | --- | --- |
| 29 Dec 2026 | Development container, made-up data | 5,000 documents, 0.5 GB, empty database | copy of the off-server folder | OK, 71 seconds | Claude (HMS-R019) |
| _pending: needs `hms_restore_check` created by the DBA_ | | | | | |

## 5. Monitoring

`hms-healthcheck.timer` runs every 2 minutes and sends one message to a chat (Slack, Teams or Google Chat) when something
is wrong, again every 30 minutes while it lasts, and once more when it is over (HMS-R027). It reports:

| What | When |
| --- | --- |
| HMS, database, Redis or worker is down | `/health/ready` does not return 200 |
| Backup | the last one failed, or none is complete for 60 minutes. Looks once `/var/backups/hms` exists |
| Server errors | any, with the kind, the place in the code and the code the user sees |
| Worker is behind | a job has waited 5 minutes |
| Jobs given up | a new one, after all retries. Queries: `docs/GO_LIVE_RUNBOOK.md`, section 6 |
| Patient messages failed | 5 or more in 15 minutes |
| Disk | 85% full |

Create `/etc/hms/monitoring.env` (`chmod 600`):
```
HMS_ALERT_WEBHOOK=https://...        # incoming webhook of the chat; without it only the journal has the alert
HMS_ALERT_CONTACT=<name of the person on call>
```
The other limits are listed at the top of `infra/monitoring/hms_healthcheck.py`. Send a test alert with
`sudo systemd-run --pipe -p EnvironmentFile=/etc/hms/monitoring.env /app/HMS/infra/monitoring/hms-healthcheck.sh --test`.
Alerts and logs hold no patient data: an error is written as its kind and its place in the code, without its text,
because a database error quotes the patient's row. Request lines leave out everything after the question mark.

**Alert drill**, before go-live and after a change here, each within 5 minutes: `sudo systemctl stop hms-worker`, then start
it again; and make one backup fail by setting `HMS_BACKUP_PUBLIC_KEY` to a file that does not exist, then set it back.

- **Outside check.** Point an external uptime monitor at `https://<HMS domain>/health/ready` as well, because a server
  that is off cannot send an alert.
- **Finding an error.** The user's message and the alert give an 8-character code:
  `journalctl -u hms-api --since today | grep -A40 <code>`. All errors: `journalctl -u hms-api | grep " ERROR "`, and the
  same with `hms-worker`.
- **Backup exit codes.** `hms-backup.service` exits 1 on a failure, 2 with no off-server target and 3 with no key.
  Check with `systemctl list-timers hms-*` and `journalctl -u hms-backup`.
- **Load**: `scripts/load/morning_rush.py` plays 50 staff with their pages open while patients arrive (HMS-R005).
  It creates made-up patients, so run it only against a test hospital, never against a hospital in use. The top of the
  file explains the settings.

## 6. Optional: picture suggestions from the notes (A-60)

A small language model on this server suggests patient-screen pictures from the doctor's notes. It needs no internet
connection and has no cost per use. Budget about 5 GB of memory, 3 GB of disk and, for a few seconds per request, four
CPU cores.

1. **Program.** Download the Linux x64 CPU build of llama.cpp from its
   [releases page](https://github.com/ggml-org/llama.cpp/releases) and unpack it so that
   `/opt/llama.cpp/llama-server` exists. Use this build: generic builds, such as the conda-forge package, don't use the
   processor's AVX2 instructions and were too slow to use in our test.
2. **Model.** Put `Qwen3.5-4B-Q4_K_M.gguf` (2.7 GB, Apache 2.0) in `/opt/hms-models/`. The tested file has SHA-256
   `00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4` (Docker Hub `ai/qwen3.5:4b-q4_K_M`).
3. **Service.** Copy `infra/systemd/hms-picture-model.service` to `/etc/systemd/system/`, then run
   `sudo systemctl daemon-reload && sudo systemctl enable --now hms-picture-model` and
   `curl -fsS http://127.0.0.1:8190/health`.
4. **HMS.** Set `PICTURE_MODEL_URL=http://127.0.0.1:8190` in `.env` and restart `hms-api` and `hms-worker`.

To switch it off, empty `PICTURE_MODEL_URL`, restart both services and run
`sudo systemctl disable --now hms-picture-model`. Suggestions by diagnosis code keep working.
