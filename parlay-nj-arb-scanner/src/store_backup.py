"""Offline, operator-only SQLite backup/recovery. Never imports an odds SDK.

Run `python -m src.store_backup --help` from the scanner directory.
"""

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .arb_alert_bot import init_db, runtime_path
from .store import (
    RECOVERY_WINDOW, SCHEMA_VERSION, connect_store, is_supported_v9_store, lease,
    recovery_hold, validate_store,
)

MANIFEST_KEY = "backup_manifest"


def utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat()


def inventory(conn):
    """Hash every table, including future additive tables and SQLite sequences."""
    result = {}
    for name, sql in conn.execute(
        "SELECT name,sql FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall():
        quoted = '"' + name.replace('"', '""') + '"'
        columns = len(conn.execute(f"PRAGMA table_info({quoted})").fetchall())
        where = " WHERE key != 'backup_manifest'" if name == "schema_meta" else ""
        digest = hashlib.sha256(sql.encode())
        count = 0
        order = ",".join(str(i + 1) for i in range(columns))
        for row in conn.execute(f"SELECT * FROM {quoted}{where} ORDER BY {order}"):
            # SQLite values may include BLOBs in future additive tables.
            values = [({"blob": value.hex()} if isinstance(value, bytes) else value) for value in row]
            digest.update(json.dumps(values, ensure_ascii=True, allow_nan=False,
                                     separators=(",", ":")).encode())
            digest.update(b"\n")
            count += 1
        result[name] = {"rows": count, "sha256": digest.hexdigest()}
    return result


def verify(conn):
    # Schema 4 backups predate only the additive sheet snapshots table.
    validate_store(conn, allow_previous=True)
    row = conn.execute("SELECT value FROM schema_meta WHERE key=?", (MANIFEST_KEY,)).fetchone()
    if not row:
        raise RuntimeError("Not a verified backup: snapshot metadata is missing.")
    manifest = json.loads(row[0])
    if manifest.get("format") != 1 or manifest.get("tables") != inventory(conn):
        raise RuntimeError("Backup content does not match its snapshot metadata.")
    datetime.fromisoformat(manifest["createdAt"])
    recovery_hold(conn)  # Reject invalid safeguard metadata, too.
    return manifest


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def staged_file(directory):
    fd, name = tempfile.mkstemp(prefix=".scanner-snapshot-", suffix=".db", dir=directory)
    os.close(fd)  # mkstemp creates the file with owner-only (0600) permissions.
    return Path(name)


def publish_snapshot(conn, destination):
    """Use SQLite's online backup API, not a filesystem copy of a live DB."""
    destination = Path(destination).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError("Backup destination already exists; choose a new name.")
    temporary = staged_file(destination.parent)
    try:
        snapshot = sqlite3.connect(temporary)
        try:
            conn.backup(snapshot)
            snapshot.execute("PRAGMA journal_mode=DELETE")
            validate_store(snapshot, allow_previous=True)
            manifest = {"format": 1, "createdAt": utc(time.time()), "tables": inventory(snapshot)}
            snapshot.execute(
                "INSERT OR REPLACE INTO schema_meta(key,value) VALUES (?,?)",
                (MANIFEST_KEY, json.dumps(manifest, sort_keys=True)),
            )
            snapshot.commit()
            verify(snapshot)
        finally:
            snapshot.close()
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        # Atomic no-clobber publication. A partial backup is never visible at
        # the requested destination, including when two operators race.
        os.link(temporary, destination)
        sync_directory(destination.parent)
        return manifest
    finally:
        temporary.unlink(missing_ok=True)


def backup(database, destination):
    database = Path(database).expanduser().resolve()
    destination = Path(destination).expanduser().resolve()
    if database == destination:
        raise ValueError("Backup must not replace the active database.")
    conn = connect_store(database, readonly=True)
    try:
        return publish_snapshot(conn, destination)
    finally:
        conn.close()


def inspect_backup(path):
    conn = connect_store(path, readonly=True)
    try:
        return verify(conn)
    finally:
        conn.close()


def restore(database, source, *, offline=False, accept_snapshot_history=False):
    if not offline or not accept_snapshot_history:
        raise ValueError("Stop all scanner/API processes and supply --offline --accept-snapshot-history. "
                         "Recovery returns history to snapshot time and pauses dashboard scans for 24 hours.")
    database = Path(database).expanduser().resolve()
    source = Path(source).expanduser().resolve()
    if source == database or (database.exists() and source.exists() and os.path.samefile(source, database)):
        raise ValueError("Restore source must be a separate verified backup.")
    guard = lease(database, exclusive=True)
    snapshot = None
    temporary = None
    rescue = None
    try:
        snapshot = connect_store(source, readonly=True)
        manifest = verify(snapshot)  # Validate before touching the target.
        temporary = staged_file(database.parent)
        staged = sqlite3.connect(temporary)
        try:
            snapshot.backup(staged)
            staged.execute("PRAGMA journal_mode=DELETE")
            verify(staged)  # Verify the exact copy to be installed, not just the source.
            version = int(staged.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0])
            legacy_v9 = version == 9 and is_supported_v9_store(staged)
            if version == 4:
                from .sheet_snapshots import migrate_table
                migrate_table(staged)
            if version < 6:
                from .spending_schema import migrate_tables
                migrate_tables(staged)
            if version < 7:
                staged.execute("""CREATE TABLE IF NOT EXISTS settlement_reviews(
                    comparison_id INTEGER PRIMARY KEY REFERENCES hedge_comparisons(id),
                    payload TEXT NOT NULL
                )""")
            if version < 8:
                from .ledger_schema import migrate_ledger
                migrate_ledger(staged)
            if version < 10 and not legacy_v9:
                from .promotion_schema import migrate_tables
                migrate_tables(staged)
            if version < 11 and not legacy_v9:
                from .settlement_schema import migrate_review_history
                migrate_review_history(staged)
            if version < SCHEMA_VERSION and not legacy_v9:
                staged.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),))
            hold_until = max(time.time() + RECOVERY_WINDOW, recovery_hold(staged))
            staged.execute("DELETE FROM schema_meta WHERE key=?", (MANIFEST_KEY,))
            staged.executemany(
                "INSERT OR REPLACE INTO schema_meta(key,value) VALUES (?,?)",
                [("recovery_hold_until", str(hold_until)),
                 ("last_restore", json.dumps({"restoredAt": utc(time.time()),
                                              "snapshotCreatedAt": manifest["createdAt"]}))],
            )
            # A saved PID/birth pair belongs to the old process/machine. Never
            # resume a queued/running job or make a paid request during recovery.
            staged.execute(
                """UPDATE dashboard_scan_jobs SET state='failed',pid=NULL,birth=NULL,
                   finished=?,message=? WHERE state IN ('queued','running')""",
                (time.time(), "Interrupted by recovery. Credits may have been consumed; saved results are retained."),
            )
            # Restored reservations belong to old processes: their spending is
            # uncertain and monthly totals need a post-restore reconciliation.
            staged.execute("""UPDATE spend_requests SET state='uncertain',finished=?
                              WHERE state='in_flight'""", (time.time(),))
            staged.execute("""UPDATE spend_scans SET state='failed',pid=NULL,birth=NULL,finished=?
                              WHERE state IN ('queued','running')""", (time.time(),))
            staged.commit()
            validate_store(staged)
        finally:
            staged.close()
        if database.exists():
            old = sqlite3.connect(database.as_uri() + "?mode=rw", uri=True, timeout=1)
            try:
                rescue = database.with_name(database.name + f".before-restore-{time.time_ns()}.sqlite3")
                publish_snapshot(old, rescue)  # Do not discard newer history without a rescue copy.
                # With every supported reader/writer stopped, retire WAL before
                # replacing the inode so old pages cannot replay over recovery.
                if old.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] != 0:
                    raise RuntimeError("Database WAL is busy; stop all processes before restoring.")
                old.execute("PRAGMA journal_mode=DELETE")
            except (sqlite3.Error, RuntimeError) as exc:
                raise RuntimeError(
                    "Could not preserve the existing store. Nothing was replaced. "
                    "If corrupt, preserve/move its entire directory offline, then restore to an absent path."
                ) from exc
            finally:
                old.close()
        # Stray sidecars at an absent target can also belong to a lost store.
        # Fail rather than applying them to an unrelated snapshot.
        if any(Path(str(database) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise RuntimeError("SQLite sidecars remain. Preserve the entire store directory offline before retrying.")
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, database)
        sync_directory(database.parent)
        return {"snapshot": manifest, "dashboardScansPausedUntil": utc(hold_until),
                "previousStoreBackup": str(rescue) if rescue else None}
    finally:
        if snapshot is not None:
            snapshot.close()
        if temporary is not None:
            for suffix in ("-wal", "-shm", "-journal"):
                Path(str(temporary) + suffix).unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)
        guard.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", help="Defaults to ARB_DB_PATH (relative to scanner project).")
    commands = parser.add_subparsers(dest="action", required=True)
    initialize = commands.add_parser("initialize", help="Explicit first installation only; never use to recover lost data.")
    initialize.add_argument("--confirm-empty-history", action="store_true", required=True)
    commands.add_parser("migrate", help="Upgrade an existing store without any paid API calls.")
    commands.add_parser("health", help="Read offline off-machine backup health without opening the live store.")
    save = commands.add_parser("backup", help="Create a consistent, verified, owner-readable snapshot.")
    save.add_argument("file")
    check = commands.add_parser("verify", help="Check snapshot integrity, schema, and complete table fingerprints.")
    check.add_argument("file")
    recover = commands.add_parser("restore", help="Replace an offline store; preserve old store and impose a safety hold.")
    recover.add_argument("file")
    recover.add_argument("--offline", action="store_true", required=True)
    recover.add_argument("--accept-snapshot-history", action="store_true", required=True)
    args = parser.parse_args()
    database = args.database or runtime_path("ARB_DB_PATH", "arb_scanner.db")
    try:
        if args.action == "health":
            from .backup_health import backup_health
            result = backup_health(database)
        elif args.action == "initialize":
            # Exclusive lease plus exclusive file creation prevent resetting an
            # existing store, even if another initializer races us.
            guard = lease(database, exclusive=True)
            try:
                if any(Path(str(Path(database).expanduser().resolve()) + suffix).exists()
                       for suffix in ("-wal", "-shm", "-journal")):
                    raise RuntimeError("SQLite sidecars exist. Preserve the old store and restore it; do not initialize.")
                fd = os.open(Path(database).expanduser().resolve(), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                os.close(fd)
            finally:
                guard.close()
            conn = init_db(database)
            conn.close()
            result = {"initialized": str(database), "warning": "Empty history explicitly accepted. Never use initialization for recovery."}
        elif args.action == "migrate":
            conn = init_db(database, allow_create=False)
            conn.close()
            result = {"migrated": str(database)}
        elif args.action == "backup":
            result = backup(database, args.file)
        elif args.action == "verify":
            result = inspect_backup(args.file)
        else:
            result = restore(database, args.file, offline=args.offline,
                             accept_snapshot_history=args.accept_snapshot_history)
        print(json.dumps(result, indent=2))
    except (OSError, sqlite3.Error, RuntimeError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"Store operation failed: {exc}\n")


if __name__ == "__main__":
    main()
