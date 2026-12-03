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
        self.assertEqual(self.run_drill()["result"], "passed")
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
        with patch.object(drill, "rehearse", side_effect=RuntimeError(
                "https://private.invalid?token=SECRET private-payload")), redirect_stdout(output):
            code = drill.main([NAME, "--accept-snapshot-history"])
        self.assertEqual(code, 1)
        report = json.loads(output.getvalue())
        self.assertEqual(report["result"], "failed")
        for private in ("SECRET", "private-payload", "https", "Traceback"):
            self.assertNotIn(private, output.getvalue())


if __name__ == "__main__":
    unittest.main()
