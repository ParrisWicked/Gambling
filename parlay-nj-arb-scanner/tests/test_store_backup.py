"""Recovery drills use only temporary stores and prohibit network calls."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from src.arb_alert_bot import init_db
from src import manual_scan as manual
from src import store_backup as recovery
from src.store import RECOVERY_WINDOW, SCHEMA_VERSION, connect_store, validate_store


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database = self.root / "source.db"
        self.snapshot = self.root / "snapshot.sqlite3"
        self.target = self.root / "recovered.db"
        self.now = time.time()
        self.env = patch.dict(os.environ, {
            "ARB_DB_PATH": str(self.database),
            "ARB_LOCK_PATH": str(self.root / "scanner.lock"),
        })
        self.env.start()
        self.network = patch("socket.socket.connect", side_effect=AssertionError("Recovery must be offline"))
        self.network.start()
        conn = init_db(str(self.database))
        conn.execute("INSERT INTO seen_arbs(fingerprint,alert_count,last_alerted_at) VALUES ('arb',4,'saved')")
        conn.execute("INSERT INTO scan_runs(ran_at,sport,credits_used,credits_remaining) VALUES ('saved','basketball_nba',8,92)")
        conn.execute("""INSERT INTO observations
            (fingerprint,sport,matchup,market_label,start_time,observed_at,payload)
            VALUES ('arb','basketball_nba','A vs B','ML','future','saved','{"historic":true}')""")
        conn.execute("""INSERT INTO hedge_comparisons(fingerprint,sport,observed_at,payload)
            VALUES ('hedge','basketball_nba','saved','{"historicHedge":true}')""")
        conn.execute("""INSERT INTO kalshi_scan_runs
            (ran_at,sport,status,markets_matched,comparisons_saved,message)
            VALUES ('saved','basketball_nba','ok',1,1,'saved')""")
        self.ids = [str(uuid.uuid4()) for _ in range(3)]
        for i, key in enumerate(self.ids):
            conn.execute("""INSERT INTO dashboard_scan_jobs
                (id,started,state,pid,birth,message,baseline) VALUES (?,?,?,123,'old','saved',1)""",
                         (key, self.now - (2 - i) * 30, ["failed", "succeeded", "running"][i]))
        conn.commit()
        conn.close()

    def tearDown(self):
        self.network.stop()
        self.env.stop()
        self.temp.cleanup()

    def snapshot_store(self):
        return recovery.backup(self.database, self.snapshot)

    def restore_store(self, target=None):
        return recovery.restore(target or self.target, self.snapshot,
                                offline=True, accept_snapshot_history=True)

    def test_known_schema_nine_ledger_store_keeps_scanner_status_available(self):
        conn = init_db(str(self.database), allow_create=False)
        for table in ("ledger_import_posts", "ledger_imports", "ledger_drafts",
                      "ledger_receipts", "ledger_reviews", "ledger_account_changes",
                      "ledger_entries", "ledger_accounts"):
            conn.execute(f'DROP TABLE "{table}"')
        conn.execute("""CREATE TABLE ledger_accounts(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, platform TEXT NOT NULL,
            opening_balance_cents INTEGER NOT NULL, opening_at TEXT NOT NULL,
            cash_verified INTEGER NOT NULL, exposure_limit_cents INTEGER,
            timezone TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE ledger_positions(
            id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES ledger_accounts(id),
            group_id TEXT, kind TEXT NOT NULL, status TEXT NOT NULL, event TEXT,
            market TEXT, selection TEXT, external_ref TEXT, placed_at TEXT NOT NULL,
            stake_cents INTEGER NOT NULL, fee_cents INTEGER NOT NULL,
            payout_cents INTEGER, outcome TEXT, tax_category TEXT NOT NULL,
            tax_reviewed INTEGER NOT NULL, evidence_ref TEXT, idempotency_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE ledger_entries(
            id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES ledger_accounts(id),
            kind TEXT NOT NULL, amount_cents INTEGER NOT NULL, position_id TEXT REFERENCES ledger_positions(id),
            occurred_at TEXT NOT NULL, note TEXT NOT NULL, category TEXT NOT NULL,
            category_reviewed INTEGER NOT NULL, evidence_ref TEXT, reversal_of TEXT REFERENCES ledger_entries(id),
            idempotency_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)""")
        conn.execute("UPDATE schema_meta SET value='9' WHERE key='schema_version'")
        conn.commit()
        conn.close()

        reopened = init_db(str(self.database), allow_create=False)
        try:
            reopened.row_factory = sqlite3.Row
            result = manual.status(reopened, now=self.now)
            self.assertTrue(result["authorized"])
            self.assertEqual(
                reopened.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],
                "9",
            )
            self.assertIn("opening_balance_cents", {
                row[1] for row in reopened.execute('PRAGMA table_info("ledger_accounts")')
            })
            recovery.backup(self.database, self.snapshot)
            self.assertTrue(recovery.inspect_backup(self.snapshot))
        finally:
            reopened.close()

    def test_full_recovery_preserves_history_limits_and_idempotency(self):
        manifest = self.snapshot_store()
        self.assertEqual(manifest["tables"]["dashboard_scan_jobs"]["rows"], 3)
        self.assertEqual(recovery.inspect_backup(self.snapshot), manifest)
        result = self.restore_store()
        self.assertIsNone(result["previousStoreBackup"])
        os.environ["ARB_DB_PATH"] = str(self.target)
        conn = manual.connection()
        try:
            self.assertEqual(conn.execute("SELECT alert_count FROM seen_arbs").fetchone()[0], 4)
            self.assertEqual(conn.execute("SELECT credits_remaining FROM scan_runs").fetchone()[0], 92)
            self.assertEqual(json.loads(conn.execute("SELECT payload FROM observations").fetchone()[0]), {"historic": True})
            self.assertEqual(json.loads(conn.execute("SELECT payload FROM hedge_comparisons").fetchone()[0]),
                             {"historicHedge": True})
            self.assertEqual(conn.execute("SELECT comparisons_saved FROM kalshi_scan_runs").fetchone()[0], 1)
            self.assertEqual([r[0] for r in conn.execute("SELECT id FROM dashboard_scan_jobs ORDER BY started")], self.ids)
            self.assertFalse(conn.execute("SELECT 1 FROM dashboard_scan_jobs WHERE state IN ('queued','running')").fetchone())
            launch = lambda _: self.fail("Recovery/hold must not launch a paid scan")
            self.assertEqual(manual.reserve(conn, self.ids[-1], launch, now=self.now + 1, configured=True)[0], 202)
            self.assertEqual(manual.reserve(conn, str(uuid.uuid4()), launch, now=self.now + 1, configured=True)[0], 429)
            status = manual.status(conn, self.now + 1)
            self.assertTrue(status["budget"]["blocked"])
            self.assertIsNotNone(status["budget"]["recoveryHoldUntil"])
            self.assertIn("Recovery safety hold", status["message"])
        finally:
            conn.close()
        conn = manual.connection()  # The hold survives a restart.
        self.assertIsNotNone(manual.status(conn, self.now + 2)["budget"]["recoveryHoldUntil"])
        after_hold = manual.status(conn, self.now + RECOVERY_WINDOW + 60)
        self.assertIsNone(after_hold["budget"]["recoveryHoldUntil"])
        self.assertEqual(after_hold["budget"]["providers"][0]["state"], "reconcile")
        self.assertTrue(after_hold["budget"]["blocked"])
        # Restoring the original IDs also preserves AUTOINCREMENT continuity.
        conn.execute("INSERT INTO scan_runs(ran_at,sport) VALUES ('after','basketball_nba')")
        self.assertEqual(conn.execute("SELECT MAX(id) FROM scan_runs").fetchone()[0], 2)
        conn.commit()
        conn.close()

    def test_old_snapshot_keeps_recovery_hold_after_scan_history_ages_out(self):
        conn = init_db(str(self.database))
        conn.execute("UPDATE dashboard_scan_jobs SET started=started-1000000")
        conn.commit()
        conn.close()
        self.snapshot_store()
        self.restore_store()
        conn = connect_store(self.target)
        conn.row_factory = sqlite3.Row
        status = manual.status(conn, self.now + 1)
        self.assertIsNotNone(status["budget"]["recoveryHoldUntil"])
        self.assertTrue(status["budget"]["blocked"])
        conn.close()

    def test_live_wal_backup_is_consistent_and_self_contained(self):
        conn = init_db(str(self.database))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("UPDATE scan_runs SET credits_remaining=77")
        conn.commit()
        conn.execute("UPDATE scan_runs SET credits_remaining=1")  # Not committed.
        self.snapshot_store()
        copied = sqlite3.connect(self.snapshot)
        self.assertEqual(copied.execute("SELECT credits_remaining FROM scan_runs").fetchone()[0], 77)
        self.assertEqual(copied.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        copied.close()
        conn.rollback()
        conn.close()
        self.assertFalse(Path(str(self.snapshot) + "-wal").exists())
        self.assertEqual(self.snapshot.stat().st_mode & 0o777, 0o600)

    def test_restore_refuses_active_store_and_preserves_original(self):
        self.snapshot_store()
        conn = init_db(str(self.database))
        before = self.database.read_bytes()
        with self.assertRaisesRegex(RuntimeError, "in use"):
            self.restore_store(self.database)
        self.assertEqual(self.database.read_bytes(), before)
        conn.close()

    def test_restore_saves_newer_history_before_replacing(self):
        self.snapshot_store()
        conn = init_db(str(self.database))
        conn.execute("INSERT INTO scan_runs(ran_at,sport) VALUES ('newer','baseball_mlb')")
        conn.commit()
        conn.close()
        result = self.restore_store(self.database)
        rescue = Path(result["previousStoreBackup"])
        self.assertEqual(recovery.inspect_backup(rescue)["tables"]["scan_runs"]["rows"], 2)
        conn = connect_store(self.database)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM scan_runs").fetchone()[0], 1)
        conn.close()

    def test_invalid_backups_never_replace_target(self):
        self.snapshot_store()
        before = self.database.read_bytes()
        for damage in ("missing-jobs", "changed-history", "future-version", "no-manifest", "corrupt"):
            bad = self.root / (damage + ".db")
            bad.write_bytes(self.snapshot.read_bytes())
            if damage == "corrupt":
                bad.write_bytes(b"not a sqlite database")
            else:
                conn = sqlite3.connect(bad)
                if damage == "missing-jobs":
                    conn.execute("DROP TABLE dashboard_scan_jobs")
                elif damage == "changed-history":
                    conn.execute("UPDATE scan_runs SET credits_remaining=1000")
                elif damage == "future-version":
                    conn.execute("UPDATE schema_meta SET value='99' WHERE key='schema_version'")
                else:
                    conn.execute("DELETE FROM schema_meta WHERE key='backup_manifest'")
                conn.commit()
                conn.close()
            with self.subTest(damage=damage), self.assertRaises((sqlite3.Error, RuntimeError)):
                recovery.restore(self.database, bad, offline=True, accept_snapshot_history=True)
            self.assertEqual(self.database.read_bytes(), before)

    def test_missing_or_damaged_runtime_store_never_resets_limits(self):
        os.environ["ARB_DB_PATH"] = str(self.target)
        with self.assertRaises(sqlite3.Error):
            manual.connection()
        self.assertFalse(self.target.exists())
        os.environ["ARB_DB_PATH"] = str(self.database)
        conn = sqlite3.connect(self.database)
        conn.execute("DROP TABLE dashboard_scan_jobs")
        conn.commit()
        conn.close()
        with self.assertRaisesRegex(RuntimeError, "dashboard_scan_jobs"):
            manual.connection()
        conn = sqlite3.connect(self.database)
        self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='dashboard_scan_jobs'").fetchone())
        conn.close()

    def test_restore_requires_both_explicit_confirmations_and_no_clobber_backups(self):
        self.snapshot_store()
        for offline, accept in [(False, False), (True, False), (False, True)]:
            with self.assertRaises(ValueError):
                recovery.restore(self.target, self.snapshot, offline=offline, accept_snapshot_history=accept)
        before = self.snapshot.read_bytes()
        with self.assertRaises(FileExistsError):
            self.snapshot_store()
        self.assertEqual(self.snapshot.read_bytes(), before)
        self.assertFalse(self.target.exists())

    def test_cli_initialization_is_explicit_and_migration_is_offline(self):
        command = [sys.executable, "-m", "src.store_backup", "--database", str(self.target)]
        project = Path(__file__).resolve().parents[1]
        initialized = subprocess.run(command + ["initialize", "--confirm-empty-history"],
                                     cwd=project, capture_output=True, text=True)
        self.assertEqual(initialized.returncode, 0, initialized.stderr)
        repeated = subprocess.run(command + ["initialize", "--confirm-empty-history"],
                                  cwd=project, capture_output=True, text=True)
        self.assertNotEqual(repeated.returncode, 0)
        conn = sqlite3.connect(self.target)
        conn.execute("UPDATE schema_meta SET value='2' WHERE key='schema_version'")
        conn.execute("DROP TABLE dashboard_scan_jobs")
        conn.commit()
        conn.close()
        migrated = subprocess.run(command + ["migrate"], cwd=project, capture_output=True, text=True)
        self.assertEqual(migrated.returncode, 0, migrated.stderr)
        conn = connect_store(self.target)
        validate_store(conn)
        self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(SCHEMA_VERSION))
        conn.row_factory = sqlite3.Row
        status = manual.status(conn, self.now + 1)
        self.assertIsNotNone(status["budget"]["recoveryHoldUntil"])
        self.assertTrue(status["budget"]["blocked"])
        conn.close()

    def test_publication_failure_leaves_no_partial_snapshot(self):
        with patch.object(recovery.os, "link", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.snapshot_store()
        self.assertFalse(self.snapshot.exists())
        self.assertFalse(list(self.root.glob(".scanner-snapshot-*")))

    def test_restore_file_size_limit_leaves_no_target_or_staged_sidecars(self):
        script = r'''
import json, resource, signal, sqlite3, sys
from pathlib import Path
from src.arb_alert_bot import init_db
from src.store_backup import backup, restore

root = Path(sys.argv[1])
source, snapshot, target = (root / "limited-source.db",
                            root / "limited-snapshot.db",
                            root / "limited-target.db")
conn = init_db(str(source))
conn.executemany(
    """INSERT INTO observations
       (fingerprint,sport,matchup,market_label,start_time,observed_at,payload)
       VALUES (?,?,?,?,?,?,?)""",
    [(f"synthetic-{i}", "synthetic", "Synthetic event", "Synthetic market",
      "2030-01-01", "2030-01-01", "x" * 700) for i in range(1200)],
)
conn.commit()
conn.close()
backup(source, snapshot)
limit = 256 * 1024
assert snapshot.stat().st_size > limit
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
try:
    restore(target, snapshot, offline=True, accept_snapshot_history=True)
except (OSError, sqlite3.Error):
    failed = True
else:
    failed = False
leftovers = list(root.glob(".scanner-snapshot-*"))
print(json.dumps({
    "restoreFailed": failed,
    "targetAbsent": not target.exists(),
    "stagedFilesRemoved": not leftovers,
}))
'''
        result = subprocess.run(
            [sys.executable, "-c", script, str(self.root)],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "restoreFailed": True,
            "targetAbsent": True,
            "stagedFilesRemoved": True,
        })

    def test_kalshi_version_three_migration_preserves_history_and_attempts(self):
        conn = sqlite3.connect(self.database)
        conn.execute("UPDATE schema_meta SET value='3' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        conn = init_db(str(self.database), allow_create=False)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM hedge_comparisons").fetchone()[0], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM kalshi_scan_runs").fetchone()[0], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM dashboard_scan_jobs").fetchone()[0], 3)
        self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],
                         str(SCHEMA_VERSION))
        conn.close()
        self.snapshot_store()
        self.restore_store()

    def test_stray_wal_or_missing_backup_does_not_create_recovery_store(self):
        with self.assertRaises(sqlite3.Error):
            self.restore_store()
        self.assertFalse(self.target.exists())
        self.snapshot_store()
        Path(str(self.target) + "-wal").write_bytes(b"preserve me")
        with self.assertRaisesRegex(RuntimeError, "sidecars"):
            self.restore_store()
        self.assertFalse(self.target.exists())


if __name__ == "__main__":
    unittest.main()
