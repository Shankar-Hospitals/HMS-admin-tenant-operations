#!/usr/bin/env python3
"""The document half of the HMS backup (HMS-R019). Python standard library and gpg only.

  snapshot  Encrypt every upload that is not in the backup yet and write an encrypted list of all of them.
  restore   Put the files of one list back into an empty folder, checking every checksum.
  check     Compare restored files with the checksums the database recorded (rows on standard input).

Each file is stored once, named by the SHA-256 of its content (``files/ab/<sha256>.gpg``), so a run every
15 minutes copies only what is new, and a changed file never replaces its earlier content.
Prints counts only: no file names, because a name can point at a patient.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

BATCH = 200
CHUNK = 1 << 20


class BackupError(Exception):
    pass


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        while chunk := source.read(CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def gpg(*args: str) -> None:
    done = subprocess.run(["gpg", "--batch", "--yes", "--quiet", *args], stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE, text=True)
    if done.returncode != 0:
        raise BackupError(f"gpg failed: {done.stderr.strip().splitlines()[-1:] or done.returncode}")


def encrypt(key: Path, *files: Path) -> None:
    gpg("--trust-model", "always", "--recipient-file", str(key), "--encrypt-files", *map(str, files))


def stored(store: Path, sha: str) -> Path:
    return store / sha[:2] / f"{sha}.gpg"


def replace_with(path: Path, text: str) -> None:
    partial = path.with_name(path.name + ".partial")
    partial.write_text(text)
    os.replace(partial, path)


def walk(root: Path):
    def stop(error: OSError):
        raise BackupError(f"a folder under {root} cannot be read") from error
    for folder, _, names in os.walk(root, onerror=stop):
        for name in names:
            path = Path(folder, name)
            if path.is_file() and not path.is_symlink():
                yield path


def copy_and_hash(source: Path, target: Path) -> str:
    """Hash the bytes that were copied, so a file being written meanwhile cannot get a wrong checksum."""
    digest = hashlib.sha256()
    with open(source, "rb") as src, open(target, "wb") as dst:
        while chunk := src.read(CHUNK):
            digest.update(chunk)
            dst.write(chunk)
    return digest.hexdigest()


def snapshot(args: argparse.Namespace) -> None:
    store: Path = args.store
    store.mkdir(parents=True, exist_ok=True)
    # What the last run saw, so unchanged files are not read again: [root, name] -> [size, mtime, sha256]
    known = {(r, n): (size, mtime, sha) for r, n, size, mtime, sha in
             (json.loads(args.index.read_text()) if args.index.exists() else [])}
    have = {p.name[:-4] for p in store.glob("??/*.gpg")}
    seen, listed, added = [], [], 0
    roots = [str(root.resolve()) for root in args.root]

    with tempfile.TemporaryDirectory(dir=store.parent, prefix=".staging-") as folder:
        staging, waiting = Path(folder), []

        def flush() -> None:
            if not waiting:
                return
            encrypt(args.key, *(staging / sha for sha in waiting))
            for sha in waiting:
                target = stored(store, sha)
                target.parent.mkdir(exist_ok=True)
                os.replace(staging / f"{sha}.gpg", target)
                (staging / sha).unlink()
            waiting.clear()

        for number, root in enumerate(roots):
            for path in walk(Path(root)):
                name = str(path.relative_to(root))
                try:
                    stat = path.stat()
                    size, mtime, sha = known.get((root, name), (None, None, None))
                    if (size, mtime) != (stat.st_size, stat.st_mtime_ns) or sha not in have:
                        incoming = staging / "incoming"
                        sha = copy_and_hash(path, incoming)
                        if sha in have:
                            incoming.unlink()
                        else:
                            os.replace(incoming, staging / sha)
                            have.add(sha)
                            waiting.append(sha)
                            added += 1
                except FileNotFoundError:
                    continue            # removed while we looked
                seen.append([root, name, stat.st_size, stat.st_mtime_ns, sha])
                listed.append([number, name, sha])
                if len(waiting) >= BATCH:
                    flush()
        flush()

        plain = staging / "list"
        plain.write_text(json.dumps({"roots": roots, "dump_sha256": args.dump_sha256, "files": listed}))
        encrypt(args.key, plain)
        shutil.move(staging / "list.gpg", args.list)
    replace_with(args.index, json.dumps(seen))
    print(f"files: {len(listed)} in the backup, {added} new")


def inside(dest: Path, name: str) -> Path:
    target = (dest / name).resolve()
    if not target.is_relative_to(dest.resolve()):
        raise BackupError("the list names a file outside the restore folder")
    return target


def restore(args: argparse.Namespace) -> None:
    manifest = json.loads(args.list.read_text())
    dest: Path = args.dest
    dest.mkdir(parents=True, exist_ok=True)
    if any(dest.iterdir()):
        raise BackupError("the restore folder is not empty")

    # HMS may have written to two upload folders over time; both go into one. Should they hold different content
    # under one name, the first folder's file wins and the other is kept beside it.
    wanted: dict[str, list[Path]] = {}
    taken: dict[Path, str] = {}
    clashes = 0
    for number, name, sha in manifest["files"]:
        target = inside(dest, name)
        if taken.get(target, sha) != sha:
            clashes += 1
            target = inside(dest, f"from-folder-{number + 1}/{name}")
        taken[target] = sha
        if target not in (targets := wanted.setdefault(sha, [])):
            targets.append(target)

    missing = [sha for sha in wanted if not stored(args.store, sha).is_file()]
    if missing:
        raise BackupError(f"{len(missing)} of {len(wanted)} files are missing from the backup")

    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".hms-restore-") as folder:
        staging, todo = Path(folder), list(wanted)
        for start in range(0, len(todo), BATCH):
            batch = todo[start:start + BATCH]
            for sha in batch:
                shutil.copyfile(stored(args.store, sha), staging / f"{sha}.gpg")
            gpg("--decrypt-files", *(str(staging / f"{sha}.gpg") for sha in batch))
            for sha in batch:
                if sha256_of(staging / sha) != sha:
                    raise BackupError("a restored file does not match its checksum")
                for target in wanted[sha]:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(staging / sha, target)
                (staging / sha).unlink()
                (staging / f"{sha}.gpg").unlink()
    print(f"files: {len(taken)} restored, every checksum matches")
    if clashes:
        print(f"files: {clashes} had two versions in the two upload folders; the second is under from-folder-N/")


def check(args: argparse.Namespace) -> None:
    good, gone, wrong = 0, 0, 0
    for line in sys.stdin:
        if not (line := line.rstrip("\n")):
            continue
        name, _, sha = line.partition("\t")
        path = inside(args.dest, name)
        if not path.is_file():
            gone += 1
        elif sha and sha256_of(path) != sha:
            wrong += 1
        else:
            good += 1
    print(f"files: {good} documents named in the database are present and correct")
    if gone or wrong:
        raise BackupError(f"{gone} documents named in the database are missing and {wrong} differ; "
                          "they were already so on the server when this backup was made")


def main() -> int:
    parser = argparse.ArgumentParser(description="HMS document backup")
    commands = parser.add_subparsers(required=True)
    one = commands.add_parser("snapshot")
    one.add_argument("--root", type=Path, action="append", required=True)
    one.add_argument("--store", type=Path, required=True)
    one.add_argument("--index", type=Path, required=True)
    one.add_argument("--key", type=Path, required=True)
    one.add_argument("--list", type=Path, required=True)
    one.add_argument("--dump-sha256", required=True)
    one.set_defaults(run=snapshot)
    two = commands.add_parser("restore")
    two.add_argument("--list", type=Path, required=True)
    two.add_argument("--store", type=Path, required=True)
    two.add_argument("--dest", type=Path, required=True)
    two.set_defaults(run=restore)
    three = commands.add_parser("check")
    three.add_argument("--dest", type=Path, required=True)
    three.set_defaults(run=check)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        args.run(args)
    except (BackupError, OSError) as error:
        # An OSError names a path, so only its kind is printed.
        print(f"files: FAILED: {error if isinstance(error, BackupError) else error.strerror or 'read or write error'}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
