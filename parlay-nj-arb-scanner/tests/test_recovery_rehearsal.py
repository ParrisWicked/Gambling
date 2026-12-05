"""Offline rehearsal coverage. Real-cloud acceptance is an explicit operator run."""

import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from src import recovery_rehearsal as drill
from src.arb_alert_bot import init_db
from src.store import RECOVERY_WINDOW
from src.store_backup import backup, restore
from src.store_backup_remote import fingerprint

NAME = "scanner-20261203T022027902501Z-0362738861954c17b674adc89fed4476.sqlite3"
OLDER_NAME = "scanner-20261202T022027902501Z-1362738861954c17b674adc89fed4476.sqlite3"


class RehearsalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.live = self.root / "live.db"
        self.env = patch.dict(os.environ, {"ARB_DB_PATH": str(self.live)})
        self.env.start()
        self.addCleanup(self.env.stop)
        # The rehearsal must not use Python network, odds calls or worker subprocesses.
        for method in ("socket.socket.connect", "socket.socket.connect_ex",
                       "subprocess.Popen", "src.manual_scan.launch_worker",
                       "src.arb_alert_bot.main", "urllib.request.urlopen"):
            guard = patch(method, side_effect=AssertionError("Forbidden rehearsal side effect"))
            guard.start()
            self.addCleanup(guard.stop)
        conn = init_db(self.live)
        conn.execute("""INSERT INTO observations
                        (fingerprint,sport,matchup,market_label,start_time,observed_at,payload)
                        VALUES ('private-id','test','A vs B','ML','future','historic','private-payload')""")
        conn.execute("INSERT INTO scan_runs(ran_at,sport) VALUES ('saved','test')")
        for state in ("queued", "running", "succeeded", "failed"):
            conn.execute("""INSERT INTO dashboard_scan_jobs
                (id,started,state,pid,birth,message,baseline) VALUES (?,?,?,123,'old','private',1)""",
                         (state, 1.0, state))
            conn.execute("""INSERT INTO spend_scans
                (id,source,started,state,pid,birth,requests_reserved,credits_reserved)
                VALUES (?,'dashboard',1,?,123,'old',2,4)""", (state, state))
        for state in ("in_flight", "succeeded", "failed", "uncertain"):
            conn.execute("""INSERT INTO spend_requests
                (id,provider,created,state,credits,tokens) VALUES (?,'parlay',1,?,2,0)""",
                         (state, state))
        conn.execute("CREATE TABLE future_history(id INTEGER PRIMARY KEY AUTOINCREMENT, payload BLOB)")
        conn.execute("INSERT INTO future_history(payload) VALUES (?)", (b"private-future",))
        conn.commit()
        conn.close()
        self.calls = []
        self.paths = []

    def snapshot(self):
        snapshot = self.root / "snapshot.sqlite3"
        manifest = backup(self.live, snapshot)
        data = snapshot.read_bytes()
        self.cloud = {
            NAME: data,
            NAME + ".verified.json": json.dumps({
                "format": 1, "object": NAME, "sha256": fingerprint(snapshot),
                "bytes": len(data), "snapshot": manifest,
            }).encode(),
            OLDER_NAME: data,
            OLDER_NAME + ".verified.json": json.dumps({
                "format": 1, "object": OLDER_NAME, "sha256": fingerprint(snapshot),
                "bytes": len(data), "snapshot": manifest,
            }).encode(),
        }
        self.original = self.live.read_bytes()
        self.live_files = set(self.root.iterdir())

    def storage(self, action, name, local):
        self.assertEqual(action, "download")
        self.calls.append(name)
        self.paths.append(Path(local))
        self.assertEqual(Path(local).stat().st_mode & 0o777, 0o600)
        Path(local).write_bytes(self.cloud[name])

    def run_drill(self):
        return drill.rehearse(NAME, accept_snapshot_history=True, remote=self.storage)

    def assert_isolated(self):
        self.assertEqual(self.live.read_bytes(), self.original)
        self.assertEqual(set(self.root.iterdir()), self.live_files)
        self.assertEqual(os.environ["ARB_DB_PATH"], str(self.live))
        self.assertTrue(all(not path.exists() for path in self.paths))

    def test_full_real_copy_roundtrip_checks_all_history_and_interruptions(self):
        self.snapshot()
        result = self.run_drill()
        self.assertEqual(result["result"], "passed")
        self.assertEqual(self.calls, [NAME + ".verified.json", NAME])
        self.assertEqual(result["checks"]["historyRows"]["observations"], 1)
        self.assertEqual(result["checks"]["historyRows"]["dashboard_scan_jobs"], 4)
        for table, count in (("dashboard_scan_jobs", 2), ("spend_scans", 2), ("spend_requests", 1)):
            self.assertEqual(result["checks"]["interruptedWork"][table]["checked"], count)
        for private in ("private-id", "private-payload", "private-future", "future_history", str(self.root)):
            self.assertNotIn(private, json.dumps(result))
        self.assertTrue(result["temporaryFilesRemoved"])
        self.assert_isolated()

    def test_empty_attempt_history_is_reported_not_fabricated(self):
        conn = sqlite3.connect(self.live)
        for table in ("dashboard_scan_jobs", "spend_requests", "spend_scans"):
            conn.execute(f"DELETE FROM {table}")
        conn.commit()
        conn.close()
        self.snapshot()
        report = self.run_drill()
        for result in report["checks"]["interruptedWork"].values():
            self.assertEqual(result, {"checked": 0, "result": "not_present_in_selected_snapshot"})
        self.assertTrue(report["checks"]["paidScansBlockedByRecoveryHold"])
        self.assert_isolated()

    def test_legacy_generation_migrates_only_isolated_copy(self):
        conn = sqlite3.connect(self.live)
        for table in ("event_snapshots", "spend_scans", "spend_requests", "spend_reconciliations"):
            conn.execute(f"DROP TABLE {table}")
        conn.execute("UPDATE schema_meta SET value='4' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        self.snapshot()
        report = self.run_drill()
        self.assertEqual(report["result"], "passed")
        self.assertEqual(report["checks"]["schemaMigration"], {
            "fromVersion": 4,
            "toVersion": 11,
            "applied": [
                "event_snapshots",
                "spending_tables",
                "settlement_reviews",
                "financial_ledger",
                "promotion_history",
                "settlement_review_history",
                "schema_version",
            ],
        })
        self.assert_isolated()

    def test_selected_generations_are_individually_rehearsed_in_given_order(self):
        self.snapshot()
        result = drill.rehearse_selected(
            [OLDER_NAME, NAME],
            accept_snapshot_history=True,
            remote=self.storage,
        )
        self.assertEqual(result["result"], "passed")
        self.assertEqual(result["selectedGenerationCount"], 2)
        self.assertEqual([item["generation"] for item in result["generationResults"]],
                         [OLDER_NAME, NAME])
        self.assertEqual(
            [item["checks"]["schemaMigration"]["fromVersion"]
             for item in result["generationResults"]],
            [11, 11],
        )
        self.assertEqual(len(self.calls), 4)
        self.assertTrue(all(item["checks"]["allTablesAndHistoryMatch"]
                            for item in result["generationResults"]))
        self.assertNotIn("private-payload", json.dumps(result))
        self.assert_isolated()

    def test_supported_legacy_v9_keeps_its_financial_history_schema(self):
        conn = sqlite3.connect(self.live)
        for table in (
            "promotion_extractions", "promotion_calculations", "promotion_reviews",
            "promotion_drafts", "ledger_import_posts", "ledger_imports", "ledger_drafts",
            "ledger_receipts", "ledger_reviews", "ledger_account_changes", "ledger_entries",
            "ledger_accounts",
        ):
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
            stake_cents INTEGER NOT NULL, fee_cents INTEGER NOT NULL, payout_cents INTEGER,
            outcome TEXT, tax_category TEXT NOT NULL, tax_reviewed INTEGER NOT NULL,
            evidence_ref TEXT, idempotency_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE ledger_entries(
            id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES ledger_accounts(id),
            kind TEXT NOT NULL, amount_cents INTEGER NOT NULL,
            position_id TEXT REFERENCES ledger_positions(id), occurred_at TEXT NOT NULL,
            note TEXT NOT NULL, category TEXT NOT NULL, category_reviewed INTEGER NOT NULL,
            evidence_ref TEXT, reversal_of TEXT REFERENCES ledger_entries(id),
            idempotency_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)""")
        conn.execute("UPDATE schema_meta SET value='9' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        self.snapshot()
        result = self.run_drill()
        self.assertEqual(result["result"], "passed")
        self.assertEqual(result["checks"]["schemaMigration"], {
            "fromVersion": 9,
            "toVersion": 9,
            "applied": [],
        })
        self.assert_isolated()

    def test_intermediate_supported_schemas_report_their_migrations(self):
        generations = []
        self.cloud = {}
        self.original = self.live.read_bytes()
        self.live_files = set(self.root.iterdir())
        extra = tempfile.TemporaryDirectory()
        self.addCleanup(extra.cleanup)
        extra_root = Path(extra.name)
        for version in (5, 6, 7, 8):
            generation = (
                f"scanner-2026120{version}T022027902501Z-{version:032x}.sqlite3"
            )
            database = extra_root / f"schema-{version}.sqlite3"
            snapshot = extra_root / f"snapshot-{version}.sqlite3"
            conn = init_db(database)
            if version < 10:
                for table in (
                    "promotion_extractions", "promotion_calculations",
                    "promotion_reviews", "promotion_drafts",
                ):
                    conn.execute(f'DROP TABLE "{table}"')
            if version < 8:
                for table in (
                    "ledger_import_posts", "ledger_imports", "ledger_drafts",
                    "ledger_receipts", "ledger_reviews", "ledger_account_changes",
                    "ledger_entries", "ledger_accounts",
                ):
                    conn.execute(f'DROP TABLE "{table}"')
            if version < 7:
                conn.execute("DROP TABLE settlement_reviews")
            if version < 6:
                for table in ("spend_reconciliations", "spend_requests", "spend_scans"):
                    conn.execute(f'DROP TABLE "{table}"')
            conn.execute(
                "UPDATE schema_meta SET value=? WHERE key='schema_version'",
                (str(version),),
            )
            conn.commit()
            conn.close()
            manifest = backup(database, snapshot)
            data = snapshot.read_bytes()
            self.cloud[generation] = data
            self.cloud[generation + ".verified.json"] = json.dumps({
                "format": 1, "object": generation, "sha256": fingerprint(snapshot),
                "bytes": len(data), "snapshot": manifest,
            }).encode()
            generations.append(generation)

        result = drill.rehearse_selected(
            generations,
            accept_snapshot_history=True,
            remote=self.storage,
        )
        self.assertEqual(result["result"], "passed", result)
        for version, item in zip((5, 6, 7, 8), result["generationResults"]):
            self.assertEqual(item["checks"]["schemaMigration"]["fromVersion"], version)
            self.assertEqual(item["checks"]["schemaMigration"]["toVersion"], 11)
            self.assertTrue(item["checks"]["allTablesAndHistoryMatch"])
        self.assert_isolated()

    def test_batch_reports_each_failure_without_stopping_later_selections(self):
        self.snapshot()
        self.cloud[OLDER_NAME] = b"corrupt private data"
        result = drill.rehearse_selected(
            [OLDER_NAME, NAME],
            accept_snapshot_history=True,
            remote=self.storage,
        )
        self.assertEqual(result["result"], "failed")
        self.assertEqual([item["result"] for item in result["generationResults"]],
                         ["failed", "passed"])
        self.assertEqual([item["generation"] for item in result["generationResults"]],
                         [OLDER_NAME, NAME])
        self.assertNotIn("corrupt private data", json.dumps(result))
        self.assert_isolated()

    def test_longer_existing_hold_is_preserved(self):
        conn = sqlite3.connect(self.live)
        conn.execute("INSERT OR REPLACE INTO schema_meta VALUES ('recovery_hold_until',?)",
                     (str(drill.time.time() + 10 * RECOVERY_WINDOW),))
        conn.commit()
        conn.close()
        self.snapshot()
        self.assertEqual(self.run_drill()["result"], "passed")
        self.assert_isolated()

    def test_missing_live_store_is_not_created(self):
        self.snapshot()
        self.live.unlink()
        self.original = None
        report = self.run_drill()
        self.assertEqual(report["result"], "passed")
        self.assertFalse(self.live.exists())

    def test_opt_in_and_valid_name_required_before_io(self):
        with self.assertRaises(ValueError):
            drill.rehearse(NAME, remote=self.storage)
        for invalid in ("latest", "../" + NAME, NAME + ".verified.json"):
            with self.assertRaises(ValueError):
                drill.rehearse(invalid, accept_snapshot_history=True, remote=self.storage)
        with self.assertRaises(ValueError):
            drill.rehearse_selected([NAME, "latest"],
                                    accept_snapshot_history=True, remote=self.storage)
        with self.assertRaises(ValueError):
            drill.rehearse_selected([NAME, NAME],
                                    accept_snapshot_history=True, remote=self.storage)
        self.assertEqual(self.calls, [])

    def test_download_failure_and_corruption_clean_up_without_restore(self):
        self.snapshot()
        for name in (NAME, NAME + ".verified.json"):
            cloud = dict(self.cloud)
            self.cloud[name] = b"corrupt private data"
            with self.subTest(name=name), patch.object(drill, "restore") as recovering:
                with self.assertRaises(Exception):
                    self.run_drill()
                recovering.assert_not_called()
            self.cloud = cloud
            self.assert_isolated()

    def test_rehearsal_detects_history_loss_attempt_changes_and_missing_hold(self):
        self.snapshot()
        for sql in (
            "DELETE FROM observations",
            "UPDATE dashboard_scan_jobs SET started=999 WHERE id='running'",
            "UPDATE dashboard_scan_jobs SET state='running' WHERE id='running'",
            "UPDATE spend_requests SET state='succeeded' WHERE id='in_flight'",
            "DELETE FROM future_history",
            "DELETE FROM schema_meta WHERE key='recovery_hold_until'",
            "INSERT OR REPLACE INTO schema_meta VALUES ('backup_manifest','{}')",
        ):
            def broken(target, source, **kwargs):
                result = restore(target, source, **kwargs)
                conn = sqlite3.connect(target)
                conn.execute(sql)
                conn.commit()
                conn.close()
                return result
            with self.subTest(sql=sql), patch.object(drill, "restore", side_effect=broken):
                with self.assertRaises(RuntimeError):
                    self.run_drill()
            self.assert_isolated()

    def test_failure_output_is_sanitized_and_nonzero(self):
        output = io.StringIO()
        with patch.object(drill, "rehearse_selected", side_effect=RuntimeError(
                "https://private.invalid?token=SECRET private-payload")), redirect_stdout(output):
            code = drill.main([NAME, "--accept-snapshot-history"])
        self.assertEqual(code, 1)
        report = json.loads(output.getvalue())
        self.assertEqual(report["result"], "failed")
        for private in ("SECRET", "private-payload", "https", "Traceback"):
            self.assertNotIn(private, output.getvalue())

    def test_any_failed_selected_generation_returns_nonzero(self):
        output = io.StringIO()
        with patch.object(drill, "rehearse_selected", return_value={
                "format": 2, "result": "failed",
                "generationResults": [{"result": "failed"}],
        }), redirect_stdout(output):
            code = drill.main([NAME, "--accept-snapshot-history"])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output.getvalue())["result"], "failed")


if __name__ == "__main__":
    unittest.main()
