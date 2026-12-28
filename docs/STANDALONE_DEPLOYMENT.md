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
| Nightly backup | 01:30 server time, kept off the server | `infra/backup/hms-backup.sh`, `infra/systemd/hms-backup.{service,timer}` |
| Restore test | into a disposable database | `infra/backup/hms-restore-check.sh` |
| Health monitoring | every 5 minutes, alert webhook | `infra/monitoring/hms-healthcheck.sh`, `infra/systemd/hms-healthcheck.{service,timer}` |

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
   sudo cp infra/nginx/hms-proxy.conf /etc/nginx/hms-proxy.conf
   sudo cp infra/nginx/hms-site.conf.example /etc/nginx/sites-available/hms
   sudo ln -s /etc/nginx/sites-available/hms /etc/nginx/sites-enabled/hms
   ```
   For the first certificate, nginx can't load the 443 block yet. Enable only the port-80 block, run
   `sudo certbot certonly --webroot -w /var/www/certbot -d <HMS domain>`, then enable the whole file.
   Run `sudo nginx -t && sudo systemctl reload nginx`. `nginx -t` checks the insurance app's config too: if it
   fails, fix only the HMS file. Certbot's timer renews the certificate.
9. **Backup and alert configuration.** Create `/etc/hms/backup.env` (`chmod 600`):
   ```
   HMS_BACKUP_REMOTE=rsync:backup@backup-host:/srv/hms     # or rclone:remote:bucket/hms
   HMS_BACKUP_KEEP_DAYS=14
   ```
   For alerts, create `/etc/hms/monitoring.env` (`chmod 600`) containing `HMS_ALERT_WEBHOOK=https://...`.
   Run one backup by hand with `sudo systemctl start hms-backup`, check `journalctl -u hms-backup`, and confirm
   the file arrived on the target. Then do the restore test (section 4).

## 2. Deploy a new version

Migrations run **before** the restart, never from a unit file.

```bash
cd /app/HMS
git fetch origin && git checkout <release tag or main commit>
sudo systemctl start hms-backup                               # fresh dump before migrating (wait for it to finish)
cd backend && .venv/bin/pip install -r requirements.txt
.venv/bin/alembic upgrade head && .venv/bin/alembic heads    # one head
cd ../frontend && npm ci && npm run build && sudo rsync -a --delete dist/ /var/www/hms/
sudo systemctl restart hms-api hms-worker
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

## 4. Restore test

This proves that the backups can be used. Run it after the first install, then once a month, and after any change
to the backup setup.

```bash
export HMS_RESTORE_DATABASE_URL=postgresql://hms_user:...@localhost:5432/hms_restore_check
infra/backup/hms-restore-check.sh                  # newest dump in /var/backups/hms
infra/backup/hms-restore-check.sh /path/to/hms-YYYYmmdd-HHMMSS.dump   # a copy fetched back from the off-server target
```

The script refuses any database whose name doesn't end in `_restore_check`, so it can never touch `hms` or
`hms_test`. Each run:

- verifies the checksum;
- restores the dump;
- checks that the Alembic version and each tenant's core tables are present;
- prints row counts per tenant (counts only, no patient data);
- empties the database again.

Record each run below. The A-23 acceptance needs at least one run from a copy fetched back from the off-server
target.

| Date | Environment | Dump (file, size) | Source (local / off-server) | Result | By |
| --- | --- | --- | --- | --- | --- |
| _pending: needs `hms_restore_check` created by the DBA_ | | | | | |

## 5. Monitoring

- **`/health/ready`** returns 200 when the database, Redis and the worker heartbeat are fine. A 503 names the
  failing part. `hms-healthcheck.timer` calls it every 5 minutes and posts to `HMS_ALERT_WEBHOOK` on failure.
  Point an external uptime monitor at `https://<HMS domain>/health/ready` as well, so that a dead server also
  raises an alert.
- **Backups**: `hms-backup.service` exits non-zero if the dump fails, and exits 2 when no off-server target is
  set. Check with `systemctl list-timers hms-*` and `systemctl status hms-backup`.
- **Errors**: `journalctl -u hms-api -p err` and `journalctl -u hms-worker -p err`. HMS logs mask phone numbers
  and never log Aadhaar, OTPs or tokens.
- **Worker queue**: dead outbox events and stuck notifications. The queries are in `docs/GO_LIVE_RUNBOOK.md`,
  section 6.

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
