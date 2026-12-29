"""HMS-R019: the backup holds the documents, encrypted, and a broken or late backup is noticed.

These tests run the real scripts with a stand-in for pg_dump. ``scripts/ci/backup-rehearsal.sh`` runs the whole
backup and restore against PostgreSQL.
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
BACKUP = REPO / "infra/backup/hms-backup.sh"
FILES = REPO / "infra/backup/hms_files.py"
HEALTH = REPO / "infra/monitoring/hms-healthcheck.sh"


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    home = tmp_path_factory.mktemp("k")
    home.chmod(0o700)
    env = {**os.environ, "GNUPGHOME": str(home)}

    def gpg(*args):
        return subprocess.run(["gpg", "--batch", "--quiet", *args], env=env, check=True, capture_output=True).stdout

    gpg("--passphrase", "", "--quick-generate-key", "HMS backup test", "rsa3072", "encr,sign", "never")
    (home / "public.asc").write_bytes(gpg("--armor", "--export"))
    yield home
    subprocess.run(["gpgconf", "--kill", "all"], env=env, check=False)


class Server:
    def __init__(self, root: Path, keys: Path):
        self.keys, self.root = keys, root
        self.uploads, self.backups, self.remote = root / "uploads", root / "backups", root / "remote"
        self.uploads.mkdir()
        tools = root / "tools"
        tools.mkdir()
        for name, body in {"pg_dump": '[ -z "${FAIL_DUMP:-}" ] || exit 1; echo made-up database', "pg_restore": "cat"}.items():
            (tools / name).write_text(f"#!/bin/sh\n{body}\n")
            (tools / name).chmod(0o755)
        self.env = {**os.environ, "PATH": f"{tools}:{os.environ['PATH']}", "HMS_DATABASE_URL": "postgresql://unused",
                    "HMS_BACKUP_DIR": str(self.backups), "HMS_BACKUP_UPLOADS": str(self.uploads),
                    "HMS_BACKUP_REMOTE": f"rsync:{self.remote}", "HMS_BACKUP_PUBLIC_KEY": str(keys / "public.asc")}

    def backup(self, **changes):
        time.sleep(1.05)            # backups are named by the second
        return subprocess.run([str(BACKUP)], env={**self.env, **changes}, capture_output=True, text=True)

    def add(self, name: str, text: str):
        path = self.uploads / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def lists(self, folder="recent"):
        return sorted((self.remote / folder).glob("*.files.gpg"))

    def restore(self, listing: Path, dest: Path):
        env = {**os.environ, "GNUPGHOME": str(self.keys)}
        plain = self.root / "list.json"
        subprocess.run(["gpg", "--batch", "--yes", "--quiet", "--output", str(plain), "--decrypt", str(listing)], env=env, check=True)
        return subprocess.run(["python3", str(FILES), "restore", "--list", str(plain), "--store", str(self.remote / "files"),
                               "--dest", str(dest)], env=env, capture_output=True, text=True)


@pytest.fixture
def server(tmp_path, keys):
    return Server(tmp_path, keys)


def test_documents_come_back_and_each_is_stored_once(server, tmp_path):
    server.add("documents/invoice/a.pdf", "first")
    server.add("documents/invoice/same.pdf", "first")
    assert server.backup().returncode == 0
    server.add("tenant-logos/logo.png", "old logo")
    assert server.backup().returncode == 0
    server.add("tenant-logos/logo.png", "new logo, changed later")
    done = server.backup()
    assert done.returncode == 0, done.stderr
    assert "3 in the backup, 1 new" in done.stdout
    assert "logo" not in done.stdout + done.stderr and "a.pdf" not in done.stdout + done.stderr

    stored = list((server.remote / "files").glob("??/*.gpg"))
    assert len(stored) == 3
    assert all(b"logo" not in p.read_bytes() and b"first" not in p.read_bytes() for p in stored)

    middle, last = server.lists()[1:]
    assert server.restore(middle, tmp_path / "middle").returncode == 0
    assert (tmp_path / "middle/tenant-logos/logo.png").read_text() == "old logo"
    assert server.restore(last, tmp_path / "last").returncode == 0
    assert (tmp_path / "last/tenant-logos/logo.png").read_text() == "new logo, changed later"
    assert (tmp_path / "last/documents/invoice/same.pdf").read_text() == "first"


def test_a_lost_or_swapped_file_fails_the_restore(server, tmp_path):
    server.add("documents/a.pdf", "one")
    server.add("documents/b.pdf", "two")
    assert server.backup().returncode == 0
    first, second = (server.remote / "files").glob("??/*.gpg")
    good = first.read_bytes()
    first.write_bytes(second.read_bytes())
    swapped = server.restore(server.lists()[0], tmp_path / "swapped")
    assert swapped.returncode == 1 and "does not match its checksum" in swapped.stderr
    first.unlink()
    lost = server.restore(server.lists()[0], tmp_path / "lost")
    assert lost.returncode == 1 and "1 of 2 files are missing" in lost.stderr
    first.write_bytes(good)
    assert server.restore(server.lists()[0], tmp_path / "good").returncode == 0
    again = server.restore(server.lists()[0], tmp_path / "good")
    assert again.returncode == 1 and "not empty" in again.stderr


def test_two_upload_folders_with_one_name_keep_both(server, tmp_path):
    other = tmp_path / "other"
    (other / "tenant-logos").mkdir(parents=True)
    (other / "tenant-logos/logo.png").write_text("from the other folder")
    server.add("tenant-logos/logo.png", "from the first folder")
    assert server.backup(HMS_BACKUP_UPLOADS=f"{server.uploads}:{other}").returncode == 0
    assert server.restore(server.lists()[0], tmp_path / "back").returncode == 0
    assert (tmp_path / "back/tenant-logos/logo.png").read_text() == "from the first folder"
    assert (tmp_path / "back/from-folder-2/tenant-logos/logo.png").read_text() == "from the other folder"


def test_nothing_is_sent_unencrypted(server):
    server.add("documents/a.pdf", "one")
    done = server.backup(HMS_BACKUP_PUBLIC_KEY="")
    assert done.returncode == 3 and "unencrypted" in done.stderr
    assert not server.remote.exists() and list(server.backups.glob("hms-*.dump"))
    assert server.backup(HMS_BACKUP_REMOTE="").returncode == 2
    assert not (server.backups / "last-complete").exists()


def test_a_missing_upload_folder_is_an_error_not_an_empty_backup(server, tmp_path):
    done = server.backup(HMS_BACKUP_UPLOADS=str(tmp_path / "gone"))
    assert done.returncode == 1 and not (server.backups / "last-complete").exists()


def test_old_backups_are_thinned_but_daily_copies_off_the_server_stay(server):
    assert server.backup().returncode == 0
    assert server.backup().returncode == 0
    assert len(server.lists("daily")) == 1 and len(server.lists("recent")) == 2
    long_ago = time.time() - 20 * 86400
    for path in list(server.backups.rglob("hms-*")):
        path = path.rename(path.with_name(f"hms-20200101{path.name[12:]}"))
        os.utime(path, (long_ago, long_ago))
    assert server.backup().returncode == 0
    assert len(server.lists("recent")) == 1
    assert len(list(server.backups.glob("hms-*.dump"))) == 1
    assert len(list((server.backups / "offsite/daily").glob("*.files.gpg"))) == 1
    assert len(server.lists("daily")) == 2


def test_a_failed_or_late_backup_raises_the_alert(server, tmp_path):
    healthy = tmp_path / "ready"
    healthy.write_text("ok")

    nothing = tmp_path / "ops-check"             # stands in for the look at the queue and the errors (HMS-R027)
    nothing.write_text("#!/bin/sh\necho '{}'\n")
    nothing.chmod(0o755)

    def health(**changes):
        return subprocess.run([str(HEALTH)], capture_output=True, text=True,
                              env={**server.env, "HMS_HEALTH_URL": healthy.as_uri(), "HMS_PYTHON": str(nothing),
                                   "HMS_STATE_DIR": str(tmp_path / "state"), "HMS_DISK_MAX_PERCENT": "101", **changes})

    assert health().returncode == 0                                       # no backup folder on this machine
    assert server.backup(FAIL_DUMP="1").returncode != 0
    failed = health()
    assert failed.returncode == 1 and "no complete backup in the last 60 minutes" in failed.stderr
    assert server.backup().returncode == 0
    assert health().returncode == 0
    old = time.time() - 2 * 3600
    os.utime(server.backups / "last-complete", (old, old))
    assert health().returncode == 1
    assert health(HMS_BACKUP_MAX_AGE_MINUTES="0").returncode == 0
    assert health(HMS_BACKUP_MAX_AGE_MINUTES="0", HMS_HEALTH_URL=(tmp_path / "none").as_uri()).returncode == 1
