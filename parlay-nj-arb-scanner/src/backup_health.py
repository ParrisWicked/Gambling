"""Offline backup health metadata. Never reads odds, cloud storage or live SQLite."""

import json
import os
import time
from datetime import datetime
from pathlib import Path

from .store_backup import staged_file, sync_directory, utc
from .recovery_copy import offsite_copy_status

FAILURES = ("verification-failed", "storage-copy-failed")
GRACE_SECONDS = 300
MESSAGES = {
    "healthy": "The last off-machine backup passed upload read-back verification.",
    "missing": "No successful verified off-machine backup has been recorded for this store.",
    "stale": "The last verified off-machine backup is overdue. Check the backup scheduler.",
    "verification-failed": "Backup verification failed. Do not rely on the latest attempt.",
    "storage-copy-failed": "The latest backup could not be copied to private storage and confirmed.",
    "unavailable": "Backup health could not be checked. Check backup configuration and metadata access.",
}


def expected_interval():
    interval = int(os.environ.get("ARB_BACKUP_INTERVAL_SECONDS", "3600"))
    if not 300 <= interval <= 86400:
        raise ValueError("Invalid backup interval.")
    return interval


def health_path(database):
    database = Path(database).expanduser().resolve()
    return database.with_name(database.name + ".backup-health.json")


def timestamp(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("UTC offset required.")
    return parsed.timestamp()


def read_record(database):
    try:
        # Bound parsing work; this file contains timestamps only, not a manifest.
        with health_path(database).open() as handle:
            record = json.loads(handle.read(4097))
    except FileNotFoundError:
        return None
    if (record.get("format") != 1 or
            record.get("failure") not in (None, *FAILURES)):
        raise ValueError("Invalid health metadata.")
    attempted = timestamp(record["lastAttemptAt"])
    success = record["lastSuccess"]
    if success is not None:
        verified = timestamp(success["verifiedAt"])
        created = timestamp(success["snapshotCreatedAt"])
        if created > verified or verified > attempted:
            raise ValueError("Invalid backup timestamps.")
    elif record["failure"] is None:
        raise ValueError("Success metadata missing.")
    return record


def record_attempt(database, *, failure=None, receipt=None):
    """Called under the backup lease; failures never advance the successful time."""
    if failure not in (None, *FAILURES):
        raise ValueError("Invalid failure state.")
    try:
        previous = read_record(database)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        previous = None  # A new fully verified backup can repair corrupt metadata.
    success = previous["lastSuccess"] if previous else None
    if failure is None:
        success = {"verifiedAt": receipt["verifiedAt"],
                   "snapshotCreatedAt": receipt["snapshot"]["createdAt"]}
    record = {"format": 1, "lastAttemptAt": utc(time.time()),
              "failure": failure, "lastSuccess": success}
    path = health_path(database)
    temporary = staged_file(path.parent)
    try:
        temporary.write_text(json.dumps(record))
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def backup_health(database, *, now=None):
    """Return an allowlisted summary, even if the store is missing or corrupt.

    This reports evidence from the last backup attempt, not continuous assurance
    that a remote object still exists. Only run_once can advance success.
    """
    now = time.time() if now is None else now
    result = {"state": "missing", "checkedAt": utc(now),
              "expectedIntervalSeconds": None, "graceSeconds": GRACE_SECONDS,
              "lastVerifiedAt": None, "snapshotCreatedAt": None,
              "lastAttemptAt": None, "nextExpectedAt": None, "overdue": False,
              "offsiteCopy": offsite_copy_status(now=now)}
    try:
        interval = expected_interval()
        result["expectedIntervalSeconds"] = interval
        record = read_record(database)
        if record:
            if timestamp(record["lastAttemptAt"]) > now:
                raise ValueError("Backup timestamp is in the future.")
            result["lastAttemptAt"] = record["lastAttemptAt"]
            success = record["lastSuccess"]
            if success:
                due = timestamp(success["verifiedAt"]) + interval
                result.update(lastVerifiedAt=success["verifiedAt"],
                              snapshotCreatedAt=success["snapshotCreatedAt"],
                              nextExpectedAt=utc(due), overdue=now > due + GRACE_SECONDS)
                result["state"] = "stale" if result["overdue"] else "healthy"
            if record["failure"]:
                result["state"] = record["failure"]
    except OSError:
        result["state"] = "unavailable"
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        result["state"] = ("unavailable" if result["expectedIntervalSeconds"] is None
                           else "verification-failed")
    result["message"] = MESSAGES[result["state"]]
    return result
