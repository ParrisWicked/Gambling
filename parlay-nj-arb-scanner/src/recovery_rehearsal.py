"""Operator-only recovery rehearsal of explicitly selected remote copies.

No live store connection, workers, odds requests, uploads, or remote deletion.
Run from the scanner directory: python -m src.recovery_rehearsal --help
"""

import argparse
import json
import re
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from .arb_alert_bot import runtime_path
from .store import (
    RECOVERY_WINDOW, SCHEMA_VERSION, connect_store, is_supported_v9_store,
    recovery_hold, validate_store,
)
from .store_backup import inventory, restore, utc
from .store_backup_remote import download_verified, fingerprint, transport

GENERATION = re.compile(r"scanner-\d{8}T\d{12}Z-[a-f0-9]{32}\.sqlite3")
INTERRUPTED_MESSAGE = (
    "Interrupted by recovery. Credits may have been consumed; saved results are retained."
)


def require(condition):
    if not condition:
        raise RuntimeError("Recovery rehearsal acceptance check failed.")


def compare_recovery(snapshot, restored, started, finished):
    """Compare every table/cell, allowing only the documented restore changes.

    Build expected state in memory from the actual downloaded copy, not from a
    synthetic fixture. Never insert artificial unfinished jobs into that copy.
    """
    from .manual_scan import status
    with closing(connect_store(snapshot, readonly=True)) as source, \
            closing(connect_store(restored, readonly=True)) as actual, \
            closing(sqlite3.connect(":memory:")) as expected:
        source.backup(expected)
        validate_store(actual)
        old_hold = recovery_hold(source)
        hold = recovery_hold(actual)
        require(hold >= max(started + RECOVERY_WINDOW, old_hold))
        require(hold <= max(finished + RECOVERY_WINDOW, old_hold))
        version = int(expected.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0])
        legacy_v9 = version == 9 and is_supported_v9_store(expected)
        migrations = []
        if version == 4:
            from .sheet_snapshots import migrate_table
            migrate_table(expected)
            migrations.append("event_snapshots")
        if version < 6:
            from .spending_schema import migrate_tables
            migrate_tables(expected)
            migrations.append("spending_tables")
        if version < 7:
            expected.execute("""CREATE TABLE IF NOT EXISTS settlement_reviews(
                    comparison_id INTEGER PRIMARY KEY REFERENCES hedge_comparisons(id),
                    payload TEXT NOT NULL
                )""")
            migrations.append("settlement_reviews")
        if version < 8:
            from .ledger_schema import migrate_ledger
            migrate_ledger(expected)
            migrations.append("financial_ledger")
        if version < 10 and not legacy_v9:
            from .promotion_schema import migrate_tables
            migrate_tables(expected)
            migrations.append("promotion_history")
        if version < 11 and not legacy_v9:
            from .settlement_schema import migrate_review_history
            migrate_review_history(expected)
            migrations.append("settlement_review_history")
        if version < SCHEMA_VERSION and not legacy_v9:
            expected.execute(
                "UPDATE schema_meta SET value=? WHERE key='schema_version'",
                (str(SCHEMA_VERSION),),
            )
            migrations.append("schema_version")
        expected_version = int(expected.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0])
        actual_version = int(actual.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()[0])
        require(actual_version == expected_version)

        interrupted = {}
        for table, pending in (
            ("dashboard_scan_jobs", ("queued", "running")),
            ("spend_scans", ("queued", "running")),
            ("spend_requests", ("in_flight",)),
        ):
            expected.row_factory = actual.row_factory = sqlite3.Row
            rows = expected.execute(f'SELECT * FROM "{table}"').fetchall()
            count = 0
            for saved in rows:
                if saved["state"] not in pending:
                    continue  # Unchanged rows are checked by full inventory below.
                recovered = actual.execute(f'SELECT * FROM "{table}" WHERE id=?',
                                           (saved["id"],)).fetchone()
                require(recovered is not None)
                end = recovered["finished"]
                require(isinstance(end, (float, int)) and started <= end <= finished)
                if table == "spend_requests":
                    expected.execute(
                        "UPDATE spend_requests SET state='uncertain',finished=? WHERE id=?",
                        (end, saved["id"]),
                    )
                elif table == "spend_scans":
                    expected.execute(
                        "UPDATE spend_scans SET state='failed',pid=NULL,birth=NULL,finished=? WHERE id=?",
                        (end, saved["id"]),
                    )
                else:
                    expected.execute(
                        """UPDATE dashboard_scan_jobs SET state='failed',pid=NULL,birth=NULL,
                           finished=?,message=? WHERE id=?""",
                        (end, INTERRUPTED_MESSAGE, saved["id"]),
                    )
                count += 1
            require(actual.execute(
                f'SELECT COUNT(*) FROM "{table}" WHERE state IN ({",".join("?" for _ in pending)})',
                pending,
            ).fetchone()[0] == 0)
            interrupted[table] = {
                "checked": count,
                "result": "passed" if count else "not_present_in_selected_snapshot",
            }

        expected.row_factory = actual.row_factory = None
        metadata = actual.execute(
            "SELECT value FROM schema_meta WHERE key='last_restore'"
        ).fetchone()
        require(metadata is not None)
        record = json.loads(metadata[0])
        source_manifest = json.loads(source.execute(
            "SELECT value FROM schema_meta WHERE key='backup_manifest'"
        ).fetchone()[0])
        require(record["snapshotCreatedAt"] == source_manifest["createdAt"])
        require(started <= datetime.fromisoformat(record["restoredAt"]).timestamp() <= finished)
        expected.execute("DELETE FROM schema_meta WHERE key='backup_manifest'")
        expected.executemany(
            "INSERT OR REPLACE INTO schema_meta(key,value) VALUES (?,?)",
            [("recovery_hold_until", str(hold)), ("last_restore", metadata[0])],
        )
        # inventory intentionally excludes backup_manifest; require its removal separately.
        require(actual.execute(
            "SELECT 1 FROM schema_meta WHERE key='backup_manifest'"
        ).fetchone() is None)
        expected_inventory = inventory(expected)
        require(expected_inventory == inventory(actual))
        actual.row_factory = sqlite3.Row
        saved_status = status(actual, now=finished)
        require(saved_status["budget"]["blocked"])
        require(saved_status["budget"]["recoveryHoldUntil"] is not None)
        require("Recovery safety hold" in saved_status["message"])
        counts = {name: expected_inventory[name]["rows"] for name in (
            "observations", "seen_arbs", "scan_runs", "dashboard_scan_jobs",
            "hedge_comparisons", "kalshi_scan_runs", "event_snapshots",
            "settlement_review_revisions",
            "spend_scans", "spend_requests", "spend_reconciliations",
        )}
    # Reopening the isolated store must retain the hold (no worker or reservation).
    with closing(connect_store(restored, readonly=True)) as reopened:
        require(recovery_hold(reopened) == hold)
        reopened.row_factory = sqlite3.Row
        reopened_status = status(reopened, now=finished)
        require(reopened_status["budget"]["blocked"])
        require(reopened_status["budget"]["recoveryHoldUntil"] is not None)
    return {
        "allTablesAndHistoryMatch": True,
        "tableCount": len(expected_inventory),
        "historyRows": counts,
        "schemaMigration": {
            "fromVersion": version,
            "toVersion": actual_version,
            "applied": migrations,
        },
        "interruptedWork": interrupted,
        "dashboardScansPausedUntil": utc(hold),
        "holdSurvivesReopen": True,
        "paidScansBlockedByRecoveryHold": True,
    }


def rehearse(name, *, accept_snapshot_history=False, remote=transport):
    """No caller-supplied target: every private file lives in a fresh temp root."""
    if not accept_snapshot_history:
        raise ValueError("Explicit snapshot-history acceptance is required.")
    if not GENERATION.fullmatch(name):
        raise ValueError("Select an exact remote snapshot generation.")

    def read_only_remote(action, object_name, local):
        require(action == "download" and object_name in (name, name + ".verified.json"))
        return remote(action, object_name, local)

    # tempfile creates mode 0700. This function never sets ARB_DB_PATH or opens
    # its value. download_verified only resolves it to prohibit live destinations.
    with tempfile.TemporaryDirectory(prefix="scanner-recovery-rehearsal-") as directory:
        root = Path(directory)
        snapshot = root / "selected.sqlite3"
        target = root / "restored.sqlite3"
        live = Path(runtime_path("ARB_DB_PATH", "arb_scanner.db")).expanduser().resolve()
        require(target.resolve() != live and snapshot.resolve() != live)
        receipt = download_verified(name, snapshot, read_only_remote)
        digest = fingerprint(snapshot)
        require(snapshot.stat().st_mode & 0o777 == 0o600)
        started = time.time()
        result = restore(target, snapshot, offline=True, accept_snapshot_history=True)
        finished = time.time()
        require(result["previousStoreBackup"] is None)
        require(target.stat().st_mode & 0o777 == 0o600)
        checks = compare_recovery(snapshot, target, started, finished)
        require(fingerprint(snapshot) == digest)
        # Allowlist only. Never emit receipt/manifest contents, row payloads,
        # identifiers, arbitrary table names, local/cloud paths or raw errors.
        report = {
            "format": 1, "result": "passed", "rehearsedAt": utc(finished),
            "generation": name, "sha256": digest,
            "snapshotCreatedAt": datetime.fromisoformat(
                receipt["snapshot"]["createdAt"]).isoformat(),
            "checks": checks,
            "scope": "selected remote snapshot only; not current live-history completeness",
            "liveStoreOpened": False, "scannerWorkersStarted": False,
            "oddsRequested": False, "remoteWritesOrDeletes": False,
        }
    # Return only after temporary private files have been removed.
    report["temporaryFilesRemoved"] = True
    return report


def rehearse_selected(names, *, accept_snapshot_history=False, remote=transport):
    """Rehearse only exact, unique generation names explicitly supplied by an operator."""
    if not accept_snapshot_history:
        raise ValueError("Explicit snapshot-history acceptance is required.")
    if not names or any(not isinstance(name, str) or not GENERATION.fullmatch(name)
                        for name in names):
        raise ValueError("Select exact remote snapshot generations.")
    if len(set(names)) != len(names):
        raise ValueError("Duplicate remote snapshot generations are not allowed.")
    selected = set(names)

    def read_only_remote(action, object_name, local):
        allowed = {
            item
            for name in selected
            for item in (name, name + ".verified.json")
        }
        require(action == "download" and object_name in allowed)
        return remote(action, object_name, local)

    results = []
    for name in names:
        try:
            results.append(rehearse(
                name,
                accept_snapshot_history=True,
                remote=read_only_remote,
            ))
        except Exception:
            # Keep a failed generation visible without including provider, SQLite,
            # local-path, or private-row details.
            results.append({
                "result": "failed",
                "generation": name,
                "message": "Selected recovery copy could not pass the isolated rehearsal.",
                "checks": {
                    "schemaMigration": {"result": "not_verified"},
                    "history": {"result": "not_verified"},
                    "interruptedWork": {"result": "not_verified"},
                },
            })
    return {
        "format": 2,
        "result": "passed" if all(item["result"] == "passed" for item in results) else "failed",
        "selectedGenerationCount": len(names),
        "generationResults": results,
        "liveStoreOpened": False,
        "scannerWorkersStarted": False,
        "oddsRequested": False,
        "remoteWritesOrDeletes": False,
        "scope": "explicitly selected remote snapshots only; not current live-history completeness",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "generations", nargs="+",
        help="One or more exact .sqlite3 names explicitly selected from store_backup_remote list.",
    )
    parser.add_argument("--accept-snapshot-history", action="store_true", required=True,
                        help="Accept historic state and a 24-hour hold in the isolated copy only.")
    args = parser.parse_args(argv)
    try:
        report = rehearse_selected(
            args.generations,
            accept_snapshot_history=args.accept_snapshot_history,
        )
    except Exception:
        # Provider/SQLite/parser errors may include credentials or private rows.
        print(json.dumps({"format": 1, "result": "failed",
                          "message": "Selected recovery copy could not pass the isolated rehearsal."}))
        return 1
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["result"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
