"""Private off-machine snapshots. No scan, restore, webhook, initialization or pruning.

The API supervises `schedule`; operators may use `once`, `list`, or
`download NAME DESTINATION`. Downloads are verified offline before publication.
No deletion action exists; retention cleanup requires explicit owner approval.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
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


SAFE_R2_ERROR = re.compile(
    r"^Private R2 (configuration|client-initialization|storage-access) failed "
    r"\((400|401|403|404|408|409|412|429|500|502|503|504|"
    r"(?:400|401|403|404|408|409|412|429|500|502|503|504)-"
    r"(?:bad-request|invalid-request|invalid-argument|access-denied|signature-does-not-match|"
    r"invalid-access-key-id|no-such-bucket|not-implemented|precondition-failed|operation-aborted|"
    r"entity-too-large|request-timeout|slow-down|internal-error)(?:-(?:checksum|conditional|content-metadata))?|"
    r"invalid-account-id|invalid-bucket-name|missing-credentials|invalid-jurisdiction|invalid-prefix|"
    r"invalid-action|invalid-object-name|invalid-list-arguments|runtime-type-error|runtime-reference-error|"
    r"runtime-error|client-initialization-error|"
    r"configuration-or-authentication)\)"
    r"\. Check R2 configuration and scoped bucket access\.\s*$"
)
SAFE_R2_REQUEST_REFERENCE = re.compile(
    r"^Private R2 request reference ([A-Za-z0-9-]{16,64})\.$"
)
SAFE_R2_MESSAGE = re.compile(
    r"^Private R2 error message: ([A-Za-z0-9 .,;:()/_-]{1,160})$"
)
SNAPSHOT_NAME = re.compile(
    r"^scanner-\d{8}T\d{12}Z-[0-9a-f]{32}\.sqlite3$"
)


class BackupTransportError(RuntimeError):
    def __init__(self, operation, phase, code, request_id=None, message=None):
        super().__init__("Private R2 request failed.")
        self.operation = operation if operation in {"list", "upload", "download"} else "unknown"
        self.phase = phase if phase in {
            "configuration", "client-initialization", "storage-access", "unrecognized-output",
        } else "unrecognized-output"
        self.code = code
        self.request_id = (
            request_id if isinstance(request_id, str)
            and SAFE_R2_REQUEST_REFERENCE.fullmatch(f"Private R2 request reference {request_id}.")
            else None
        )
        self.message = (
            message if isinstance(message, str)
            and SAFE_R2_MESSAGE.fullmatch(f"Private R2 error message: {message}")
            else None
        )


class BackupAttemptError(RuntimeError):
    def __init__(
        self, failure, r2_operation=None, r2_phase=None, r2_code=None,
        r2_request_id=None, r2_message=None,
    ):
        super().__init__("Backup attempt failed.")
        self.failure = failure
        self.r2_operation = r2_operation
        self.r2_phase = r2_phase
        self.r2_code = r2_code
        self.r2_request_id = r2_request_id
        self.r2_message = r2_message


def transport(action, name=None, local=None):
    script = os.environ.get("ARB_BACKUP_TRANSPORT") or str(
        Path(__file__).resolve().parents[2] / "artifacts/api-server/dist/backup-storage.mjs")
    command = ["node", script, action]
    if name is not None:
        command += [name, str(local)]
    # Never log captured provider errors, URLs or environment values.
    result = subprocess.run(command, capture_output=True, timeout=180, check=False)
    if result.returncode:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        lines = message.splitlines()
        match = next((SAFE_R2_ERROR.fullmatch(line.strip()) for line in lines
                      if SAFE_R2_ERROR.fullmatch(line.strip())), None)
        reference = next((SAFE_R2_REQUEST_REFERENCE.fullmatch(line.strip()) for line in lines
                          if SAFE_R2_REQUEST_REFERENCE.fullmatch(line.strip())), None)
        safe_message = next((SAFE_R2_MESSAGE.fullmatch(line.strip()) for line in lines
                             if SAFE_R2_MESSAGE.fullmatch(line.strip())), None)
        phase, code = match.groups() if match else ("unrecognized-output", "unclassified-output")
        request_id = reference.group(1) if match and reference else None
        message_text = safe_message.group(1) if match and safe_message else None
        raise BackupTransportError(action, phase, code, request_id, message_text)
    return result.stdout.decode()


def fingerprint(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def download_verified(name, destination, remote=transport):
    """Retrieve without touching any live store; publish only a fully checked file."""
    destination = Path(destination).expanduser().resolve()
    receipt_destination = Path(str(destination) + ".verified.json")
    live = Path(runtime_path("ARB_DB_PATH", "arb_scanner.db")).expanduser().resolve()
    if destination == live:
        raise ValueError("Download must not target the configured live database, even if missing.")
    if destination.exists() or receipt_destination.exists():
        raise FileExistsError("Download destination or receipt exists; choose a new offline path.")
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
        receipt_path.write_text(json.dumps(receipt, sort_keys=True, indent=2))
        with receipt_path.open("rb") as handle:
            os.fsync(handle.fileno())
        snapshot_published = False
        receipt_published = False
        try:
            os.link(local, destination)  # Atomic no-clobber, including races.
            snapshot_published = True
            os.link(receipt_path, receipt_destination)
            receipt_published = True
            sync_directory(destination.parent)
        except Exception:
            if receipt_published:
                receipt_destination.unlink(missing_ok=True)
            if snapshot_published:
                destination.unlink(missing_ok=True)
            sync_directory(destination.parent)
            raise
        return receipt


def export_latest(destination_dir=None, remote=transport):
    """List R2 receipts and retrieve the latest matching snapshot and sidecar."""
    listed = json.loads(remote("list"))
    if not isinstance(listed, list):
        raise RuntimeError("R2 backup listing was not a list.")
    candidates = []
    for receipt_name in listed:
        if not isinstance(receipt_name, str) or not receipt_name.endswith(".verified.json"):
            continue
        name = receipt_name[:-len(".verified.json")]
        if SNAPSHOT_NAME.fullmatch(name):
            candidates.append(name)
    if not candidates:
        raise RuntimeError("R2 has no receipt-backed snapshot to export.")
    name = max(candidates)

    if destination_dir is None:
        destination_dir = Path(__file__).resolve().parents[1] / "backups" / "recovery-export"
    destination_dir = Path(destination_dir).expanduser()
    if destination_dir.is_symlink():
        raise ValueError("Recovery export directory must not be a symlink.")
    destination_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    destination_dir = destination_dir.resolve()
    if not destination_dir.is_dir():
        raise ValueError("Recovery export destination is not a directory.")
    os.chmod(destination_dir, 0o700)
    destination = destination_dir / name
    receipt = download_verified(name, destination, remote)
    return name, receipt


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
        if isinstance(exc, BackupTransportError):
            raise BackupAttemptError(
                failure, exc.operation, exc.phase, exc.code, exc.request_id, exc.message,
            ) from exc
        raise BackupAttemptError(failure) from exc


def schedule(interval, run=run_once, sleep=time.sleep):
    while True:
        try:
            result = run()
            if "skipped" not in result:
                print(json.dumps({"object": result["object"], "verifiedAt": result["verifiedAt"]}),
                      flush=True)
            sleep(interval)
        except BackupAttemptError as exc:
            # Do not include provider output, secrets, database data or URLs.
            detail = ""
            if exc.r2_operation:
                detail = (
                    f"; R2 {exc.r2_operation} {exc.r2_phase} code {exc.r2_code}"
                )
                if exc.r2_request_id:
                    detail += f"; R2 request reference {exc.r2_request_id}"
                if exc.r2_message:
                    detail += f"; R2 message {exc.r2_message}"
            print(
                f"Backup failed ({exc.failure}{detail}); retrying in 300 seconds. "
                "Previous remote generations retained.",
                file=sys.stderr, flush=True,
            )
            sleep(300)
        except Exception:
            print("Backup failed; retrying in 300 seconds. Previous remote generations retained.",
                  file=sys.stderr, flush=True)
            sleep(300)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("once")
    commands.add_parser("list")
    commands.add_parser("schedule")
    commands.add_parser("export-latest")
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
        elif args.action == "export-latest":
            export_latest()
            print("R2 recovery export downloaded and verified.")
        else:
            print(json.dumps(download_verified(args.name, args.destination), indent=2))
    except Exception:
        parser.exit(1, "Backup operation failed. Check the store, private storage access and destination; no restore or scan was performed.\n")


if __name__ == "__main__":
    main()
