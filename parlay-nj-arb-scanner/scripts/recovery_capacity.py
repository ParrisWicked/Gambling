"""Measure offline SQLite restore/rehearsal capacity using synthetic local stores.

Run from parlay-nj-arb-scanner:
    python -m scripts.recovery_capacity --rows 10000 50000 100000

All databases live in private temporary directories and are removed on exit.
The report contains only synthetic row counts and resource measurements.
"""

import argparse
import json
import os
import resource
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from src.arb_alert_bot import init_db
from src.recovery_rehearsal import compare_recovery
from src.store_backup import backup, inventory, restore

PAYLOAD = json.dumps({
    "event": "Synthetic event",
    "market": "Synthetic moneyline",
    "quotes": [
        {"book": "Synthetic Book A", "side": "home", "price": -108},
        {"book": "Synthetic Book B", "side": "away", "price": 102},
        {"book": "Synthetic Exchange", "side": "home", "price": -105},
        {"book": "Synthetic Book C", "side": "home", "price": -110},
        {"book": "Synthetic Book D", "side": "away", "price": 105},
        {"book": "Synthetic Book E", "side": "home", "price": -106},
        {"book": "Synthetic Book F", "side": "away", "price": 101},
        {"book": "Synthetic Book G", "side": "home", "price": -109},
        {"book": "Synthetic Book H", "side": "away", "price": 104},
    ],
    "observed": {"edgePct": 1.42, "stake": 25.0, "currency": "USD"},
    "notes": "Synthetic capacity-test data; no real teams, accounts, or offers.",
}, separators=(",", ":"))


def tree_bytes(root):
    total = 0
    for path in root.rglob("*"):
        try:
            if path.is_file():
                total += path.stat().st_size
        except FileNotFoundError:
            pass
    return total


class DiskPeak:
    def __init__(self, root):
        self.root = root
        self.peak = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._sample, daemon=True)

    def _sample(self):
        while not self.stop.is_set():
            self.peak = max(self.peak, tree_bytes(self.root))
            self.stop.wait(0.01)
        self.peak = max(self.peak, tree_bytes(self.root))

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()


def populate(path, rows):
    conn = init_db(str(path))
    try:
        batch = []
        for index in range(rows):
            batch.append((
                f"synthetic-{index:09d}", "synthetic", f"Event {index % 5000}",
                "Synthetic moneyline", f"2030-01-{index % 28 + 1:02d}T00:00:00Z",
                f"2030-01-{index % 28 + 1:02d}T00:00:00Z", PAYLOAD,
            ))
            if len(batch) == 1000:
                conn.executemany(
                    """INSERT INTO observations
                       (fingerprint,sport,matchup,market_label,start_time,observed_at,payload)
                       VALUES (?,?,?,?,?,?,?)""",
                    batch,
                )
                batch.clear()
        if batch:
            conn.executemany(
                """INSERT INTO observations
                   (fingerprint,sport,matchup,market_label,start_time,observed_at,payload)
                   VALUES (?,?,?,?,?,?,?)""",
                batch,
            )
        conn.commit()
    finally:
        conn.close()


def benchmark(rows):
    with tempfile.TemporaryDirectory(prefix="scanner-capacity-") as directory:
        root = Path(directory)
        source = root / "synthetic-source.sqlite3"
        snapshot = root / "synthetic-snapshot.sqlite3"
        target = root / "synthetic-restored.sqlite3"
        populate(source, rows)
        with DiskPeak(root) as disk:
            backup_started = time.perf_counter()
            backup(source, snapshot)
            backup_seconds = time.perf_counter() - backup_started

            with sqlite3.connect(snapshot) as conn:
                inventory_started = time.perf_counter()
                snapshot_inventory = inventory(conn)
                inventory_seconds = time.perf_counter() - inventory_started
            del snapshot_inventory

            restore_started = time.time()
            restore_elapsed_started = time.perf_counter()
            restore(target, snapshot, offline=True, accept_snapshot_history=True)
            restore_seconds = time.perf_counter() - restore_elapsed_started
            restore_finished = time.time()

            compare_started = time.perf_counter()
            checks = compare_recovery(snapshot, target, restore_started, restore_finished)
            compare_seconds = time.perf_counter() - compare_started

        result = {
            "syntheticObservationRows": rows,
            "syntheticPayloadBytesPerRow": len(PAYLOAD.encode()),
            "sourceDatabaseBytes": source.stat().st_size,
            "snapshotBytes": snapshot.stat().st_size,
            "backupSeconds": round(backup_seconds, 3),
            "inventorySeconds": round(inventory_seconds, 3),
            "restoreSeconds": round(restore_seconds, 3),
            "expectedStateComparisonSeconds": round(compare_seconds, 3),
            "peakProcessMemoryMiB": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
            "peakIsolatedWorkingSetMiB": round(disk.peak / (1024 * 1024), 1),
            "checksPassed": checks["allTablesAndHistoryMatch"],
            "tableCount": checks["tableCount"],
        }
    return result


def fail_under_file_limit():
    with tempfile.TemporaryDirectory(prefix="scanner-capacity-failure-") as directory:
        root = Path(directory)
        source = root / "synthetic-source.sqlite3"
        snapshot = root / "synthetic-snapshot.sqlite3"
        target = root / "synthetic-restored.sqlite3"
        populate(source, 3000)
        backup(source, snapshot)
        original_size = snapshot.stat().st_size

        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (512 * 1024, 512 * 1024))
        try:
            restore(target, snapshot, offline=True, accept_snapshot_history=True)
        except (OSError, sqlite3.Error):
            pass
        else:
            raise RuntimeError("The restore unexpectedly succeeded under the synthetic file-size limit.")

        staged_files = list(root.glob(".scanner-snapshot-*"))
        if target.exists() or staged_files:
            raise RuntimeError("Failed restore left a target or staged database behind.")
        return {
            "result": "clean_failure",
            "syntheticSnapshotBytes": original_size,
            "fileSizeLimitBytes": 512 * 1024,
            "targetAbsent": True,
            "stagedDatabaseFilesRemoved": True,
            "liveStoreUsed": False,
            "remoteStorageUsed": False,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", nargs="+", type=int, default=[10000, 50000, 100000])
    parser.add_argument("--check-space-failure", action="store_true")
    parser.add_argument("--single-workload", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.single_workload is not None:
        print(json.dumps(benchmark(args.single_workload), sort_keys=True))
        return
    if any(value <= 0 for value in args.rows):
        parser.error("row counts must be positive")
    results = []
    for rows in args.rows:
        completed = subprocess.run(
            [os.sys.executable, "-m", "scripts.recovery_capacity",
             "--single-workload", str(rows)],
            check=False, capture_output=True, text=True,
        )
        if completed.returncode:
            raise RuntimeError("A synthetic workload failed; no report was produced.")
        results.append(json.loads(completed.stdout))
    report = {
        "format": 1,
        "environment": {
            "python": ".".join(map(str, os.sys.version_info[:3])),
            "sqlite": sqlite3.sqlite_version,
        },
        "workloads": results,
    }
    if args.check_space_failure:
        report["constrainedRestore"] = fail_under_file_limit()
    print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
