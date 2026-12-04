"""Record sanitized verification dates for a separately controlled recovery copy."""

import argparse
import json
import os
import tempfile
import time
from datetime import date, datetime, timezone
from pathlib import Path

from .store_backup import sync_directory

STATUS_PATH = Path(__file__).resolve().parents[1] / "offsite-copy-verification.json"
STALE_AFTER_DAYS = 90
STATUS_KEYS = {"format", "verifiedOn", "snapshotDate"}


def parse_date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Dates must use YYYY-MM-DD.")
    return parsed


def _read_record(path):
    with path.open(encoding="utf-8") as handle:
        record = json.loads(handle.read(1025))
    if not isinstance(record, dict) or set(record) != STATUS_KEYS or record["format"] != 1:
        raise ValueError("Invalid off-site verification record.")
    verified_on = parse_date(record["verifiedOn"])
    snapshot_date = parse_date(record["snapshotDate"])
    if snapshot_date > verified_on:
        raise ValueError("Snapshot date cannot be after the verification date.")
    return verified_on, snapshot_date


def record_verification(verified_on, snapshot_date, *, path=None, today=None):
    """Atomically store only dates; never stores identity, path, or integrity data."""
    verified_on = parse_date(verified_on)
    snapshot_date = parse_date(snapshot_date)
    today = datetime.now(timezone.utc).date() if today is None else today
    if verified_on > today:
        raise ValueError("Verification date cannot be in the future.")
    if snapshot_date > verified_on:
        raise ValueError("Snapshot date cannot be after the verification date.")

    path = STATUS_PATH if path is None else Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".offsite-copy-", suffix=".json", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"format": 1, "verifiedOn": verified_on.isoformat(),
                       "snapshotDate": snapshot_date.isoformat()}, handle,
                      sort_keys=True, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)
    return offsite_copy_status(path=path, now=time.time())


def offsite_copy_status(*, path=None, now=None):
    path = STATUS_PATH if path is None else Path(path)
    now = time.time() if now is None else now
    result = {
        "state": "missing", "verifiedOn": None, "snapshotDate": None,
        "ageDays": None, "staleAfterDays": STALE_AFTER_DAYS,
        "message": "No off-site copy has been recorded as verified.",
    }
    try:
        verified_on, snapshot_date = _read_record(path)
        today = datetime.fromtimestamp(now, timezone.utc).date()
        if verified_on > today:
            raise ValueError("Verification date is in the future.")
        # A recent re-check cannot make an old snapshot current: the archive
        # protects history only through the date represented by the snapshot.
        age_days = (today - snapshot_date).days
        state = "stale" if age_days > STALE_AFTER_DAYS else "verified"
        result.update(
            state=state,
            verifiedOn=verified_on.isoformat(),
            snapshotDate=snapshot_date.isoformat(),
            ageDays=age_days,
            message=("The off-site snapshot is older than "
                     f"{STALE_AFTER_DAYS} days." if state == "stale"
                     else "The off-site snapshot is within the "
                          f"{STALE_AFTER_DAYS}-day freshness window."),
        )
    except FileNotFoundError:
        pass
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError):
        result.update(state="unavailable",
                      message="Off-site verification dates could not be read.")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    record = commands.add_parser("record", help="Record a sanitized off-site copy verification.")
    record.add_argument("--verified-on", required=True, help="Verification date in YYYY-MM-DD format.")
    record.add_argument("--snapshot-date", required=True, help="Snapshot date in YYYY-MM-DD format.")
    commands.add_parser("status", help="Read the recorded off-site verification dates.")
    args = parser.parse_args()
    try:
        if args.action == "record":
            result = record_verification(args.verified_on, args.snapshot_date)
        else:
            result = offsite_copy_status()
        print(json.dumps(result, indent=2))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Off-site verification record was not updated: {exc}\n")


if __name__ == "__main__":
    main()
