"""Private off-machine snapshots. No scan, restore, webhook or initialization.

The API supervises `schedule`; operators may use `once`, `list`, or
`download NAME DESTINATION`. Downloads are verified offline before publication.
"""

import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .arb_alert_bot import runtime_path
from .store_backup import backup, inspect_backup, sync_directory
from .backup_health import expected_interval, record_attempt


class BackupAttemptError(RuntimeError):
    def __init__(self, failure):
        super().__init__("Backup attempt failed.")
        self.failure = failure


def transport(action, name=None, local=None):
    script = os.environ.get("ARB_BACKUP_TRANSPORT") or str(
        Path(__file__).resolve().parents[2] / "artifacts/api-server/dist/backup-storage.mjs")
    command = ["node", script, action]
    if name is not None:
        command += [name, str(local)]
    # Never log captured provider errors, URLs or environment values.
    result = subprocess.run(command, capture_output=True, timeout=180, check=False)
    if result.returncode:
        raise RuntimeError("Private backup storage operation failed.")
    return result.stdout.decode()


def fingerprint(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def download_verified(name, destination, remote=transport):
    """Retrieve without touching any live store; publish only a fully checked file."""
    destination = Path(destination).expanduser().resolve()
    live = Path(runtime_path("ARB_DB_PATH", "arb_scanner.db")).expanduser().resolve()
    if destination == live:
        raise ValueError("Download must not target the configured live database, even if missing.")
    if destination.exists():
        raise FileExistsError("Download destination exists; choose a new offline path.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".backup-download-", dir=destination.parent) as temp:
        local = Path(temp) / "snapshot.sqlite3"
        receipt_path = Path(temp) / "receipt.json"
        # Create owner-only files before the transport writes bytes.
        for path in (local, receipt_path):
            path.touch(mode=0o600)
        remote("download", name + ".verified.json", receipt_path)
        receipt = json.loads(receipt_path.read_text())
        if receipt["format"] != 1 or receipt["object"] != name:
            raise RuntimeError("Backup receipt does not match requested snapshot.")
        remote("download", name, local)
        manifest = inspect_backup(local)  # SQLite-only verification; no network here.
        if (fingerprint(local) != receipt["sha256"] or
                local.stat().st_size != receipt["bytes"] or manifest != receipt["snapshot"]):
            raise RuntimeError("Downloaded snapshot does not match verified upload.")
        with local.open("rb") as handle:
            os.fsync(handle.fileno())
        os.link(local, destination)  # Atomic no-clobber, including races.
        sync_directory(destination.parent)
        return receipt


def run_once(database=None, remote=transport):
    database = Path(database or runtime_path("ARB_DB_PATH", "arb_scanner.db")).expanduser().resolve()
    # Separate from the live maintenance/scanner lease. The flock is released on
    # crashes; never unlink it. One lock covers snapshot, upload and verification.
    lock = database.with_name(database.name + ".backup.lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "w") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"skipped": "Another backup owns the store backup lease."}
        try:
            receipt = copy_verified(database, remote)
        except BackupAttemptError as exc:
            # Keep raw exceptions private; a failed attempt preserves last success.
            record_attempt(database, failure=exc.failure)
            raise
        record_attempt(database, receipt=receipt)
        return receipt


def copy_verified(database, remote):
    """Separate verification failures from transport failures without logging data."""
    failure = "verification-failed"
    try:
        # Runtime-only receipt beside the sole source store; never inside SQLite.
        spool = database.parent / "backups"
        spool.mkdir(mode=0o700, exist_ok=True)
        name = "scanner-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid.uuid4().hex + ".sqlite3"
        with tempfile.TemporaryDirectory(prefix=".upload-", dir=spool) as temp:
            snapshot = Path(temp) / name
            manifest = backup(database, snapshot)  # Publishes only verified SQLite.
            if inspect_backup(snapshot) != manifest:
                raise RuntimeError("Local snapshot verification changed.")
            digest = fingerprint(snapshot)
            failure = "storage-copy-failed"
            remote("upload", name, snapshot)
            downloaded = Path(temp) / "download.sqlite3"
            downloaded.touch(mode=0o600)
            remote("download", name, downloaded)
            failure = "verification-failed"
            if fingerprint(downloaded) != digest or inspect_backup(downloaded) != manifest:
                raise RuntimeError("Uploaded snapshot failed read-back verification.")
            receipt = {
                "format": 1, "object": name, "sha256": digest,
                "bytes": snapshot.stat().st_size, "snapshot": manifest,
                "verifiedAt": datetime.now(timezone.utc).isoformat(),
            }
            receipt_path = Path(temp) / "receipt.json"
            receipt_path.touch(mode=0o600)
            receipt_path.write_text(json.dumps(receipt, sort_keys=True))
            with receipt_path.open("rb") as handle:
                os.fsync(handle.fileno())
            # A snapshot is selectable only after its verified receipt exists.
            # Incomplete uploads never advance success or replace older backups.
            failure = "storage-copy-failed"
            remote("upload", name + ".verified.json", receipt_path)
            os.replace(receipt_path, spool / "last-verified.json")
            sync_directory(spool)
            return receipt
    except Exception as exc:
        raise BackupAttemptError(failure) from exc


def schedule(interval, run=run_once, sleep=time.sleep):
    while True:
        try:
            result = run()
            if "skipped" not in result:
                print(json.dumps({"object": result["object"], "verifiedAt": result["verifiedAt"]}),
                      flush=True)
            sleep(interval)
        except Exception:
            # Do not include provider output, secrets, database data or URLs.
            print("Backup failed; retrying in 300 seconds. Previous remote generations retained.",
                  file=sys.stderr, flush=True)
            sleep(300)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("once")
    commands.add_parser("list")
    commands.add_parser("schedule")
    get = commands.add_parser("download")
    get.add_argument("name")
    get.add_argument("destination")
    args = parser.parse_args()
    try:
        if args.action == "schedule":
            schedule(expected_interval())
        elif args.action == "once":
            print(json.dumps(run_once(), indent=2))
        elif args.action == "list":
            print(transport("list"), end="")
        else:
            print(json.dumps(download_verified(args.name, args.destination), indent=2))
    except Exception:
        parser.exit(1, "Backup operation failed. Check the store, private storage access and destination; no restore or scan was performed.\n")


if __name__ == "__main__":
    main()
