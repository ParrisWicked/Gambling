"""Off-machine backup drills: synthetic store, in-memory cloud, blocked sockets."""

import fcntl
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.arb_alert_bot import init_db
from src import store_backup_remote as remote
from src.store_backup import inspect_backup


class RemoteBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "source.db"
        env = patch.dict(os.environ, {"ARB_DB_PATH": str(self.database)})
        env.start()
        self.addCleanup(env.stop)
        net = patch("socket.socket.connect", side_effect=AssertionError("No network in offline drill"))
        net.start()
        self.addCleanup(net.stop)
        conn = init_db(self.database)
        conn.execute("INSERT INTO scan_runs(ran_at,sport,credits_remaining) VALUES ('historical','test',92)")
        conn.commit()
        conn.close()
        self.cloud = {}
        self.calls = []

    def storage(self, action, name, path):
        self.calls.append((action, name))
        if action == "upload":
            self.assertNotIn(name, self.cloud, "Remote generations cannot be overwritten")
            if name.endswith(".sqlite3"):
                inspect_backup(path)  # Upload input must already be verified.
                self.assertEqual(Path(path).stat().st_mode & 0o777, 0o600)
            self.cloud[name] = Path(path).read_bytes()
        elif action == "download":
            Path(path).write_bytes(self.cloud[name])
        else:
            self.fail("No deletion or restore operations are permitted")

    def run_backup(self, storage=None):
        return remote.run_once(self.database, storage or self.storage)

    def test_round_trip_offline_and_multiple_generations(self):
        original = remote.fingerprint(self.database)
        first = self.run_backup()
        second = self.run_backup()
        self.assertNotEqual(first["object"], second["object"])
        self.assertEqual(len(self.cloud), 4)
        target = self.root / "offline" / "retrieved.sqlite3"
        receipt = remote.download_verified(first["object"], target, self.storage)
        self.assertEqual(receipt, first)
        self.assertEqual(inspect_backup(target), first["snapshot"])
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        self.assertEqual(remote.fingerprint(self.database), original)
        self.assertFalse(list((self.root / "backups").glob(".upload-*")))
        self.assertEqual(json.loads((self.root / "backups/last-verified.json").read_text()), second)

    def test_failed_local_verification_never_uploads(self):
        with patch.object(remote, "backup", side_effect=RuntimeError("bad source")):
            with self.assertRaises(RuntimeError):
                self.run_backup()
        self.assertEqual(self.calls, [])

    def test_changed_snapshot_before_upload_is_rejected(self):
        with patch.object(remote, "inspect_backup", side_effect=RuntimeError("changed")):
            with self.assertRaises(RuntimeError):
                self.run_backup()
        self.assertEqual(self.calls, [])

    def test_missing_store_never_initializes_or_uploads(self):
        self.database.unlink()
        with self.assertRaises((RuntimeError, OSError, sqlite3.Error)):
            self.run_backup()
        self.assertFalse(self.database.exists())
        self.assertEqual(self.calls, [])

    def test_upload_failure_preserves_previous_known_good(self):
        first = self.run_backup()
        cloud = self.cloud.copy()
        def fail(*_):
            raise RuntimeError("storage unavailable")
        with self.assertRaises(RuntimeError):
            self.run_backup(fail)
        self.assertEqual(self.cloud, cloud)
        self.assertEqual(json.loads((self.root / "backups/last-verified.json").read_text()), first)

    def test_failed_readback_does_not_publish_success_receipt(self):
        first = self.run_backup()
        def corrupt(action, name, path):
            self.storage(action, name, path)
            if action == "download":
                Path(path).write_bytes(b"incomplete")
        with self.assertRaises(RuntimeError):
            self.run_backup(corrupt)
        receipts = [key for key in self.cloud if key.endswith(".verified.json")]
        self.assertEqual(receipts, [first["object"] + ".verified.json"])
        self.assertEqual(json.loads((self.root / "backups/last-verified.json").read_text()), first)

    def test_receipt_upload_failure_does_not_advance_success(self):
        first = self.run_backup()
        def fail_receipt(action, name, path):
            if action == "upload" and name.endswith(".json"):
                raise RuntimeError("receipt upload failed")
            self.storage(action, name, path)
        with self.assertRaises(RuntimeError):
            self.run_backup(fail_receipt)
        self.assertEqual(json.loads((self.root / "backups/last-verified.json").read_text()), first)
        self.assertIn(first["object"], self.cloud)

    def test_overlapping_backup_skips_without_touching_storage(self):
        lock = self.database.with_name(self.database.name + ".backup.lock")
        with lock.open("w") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertIn("skipped", self.run_backup())
        self.assertFalse(self.cloud)
        self.assertIn("object", self.run_backup())  # Lock remains reusable.

    def test_download_rejects_corruption_and_receipt_mismatch(self):
        receipt = self.run_backup()
        key = receipt["object"]
        for damaged in ("snapshot", "digest", "name"):
            with self.subTest(damaged=damaged):
                data = dict(receipt)
                if damaged == "digest":
                    data["sha256"] = "0" * 64
                if damaged == "name":
                    data["object"] = "another"
                self.cloud[key + ".verified.json"] = json.dumps(data).encode()
                original = self.cloud[key]
                if damaged == "snapshot":
                    self.cloud[key] = b"invalid"
                target = self.root / (damaged + ".sqlite3")
                with self.assertRaises((RuntimeError, sqlite3.Error)):
                    remote.download_verified(key, target, self.storage)
                self.assertFalse(target.exists())
                self.cloud[key] = original

    def test_download_never_overwrites_or_recreates_live_store(self):
        receipt = self.run_backup()
        with self.assertRaises(ValueError):
            remote.download_verified(receipt["object"], self.database, self.storage)
        self.database.unlink()
        with self.assertRaises(ValueError):
            remote.download_verified(receipt["object"], self.database, self.storage)
        target = self.root / "existing.sqlite3"
        target.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            remote.download_verified(receipt["object"], target, self.storage)
        self.assertEqual(target.read_bytes(), b"keep")

    def test_scheduler_retries_failures_without_claiming_success(self):
        calls = []
        def fail():
            calls.append("run")
            raise RuntimeError("private failure details")
        def stop(seconds):
            self.assertEqual(seconds, 300)
            raise KeyboardInterrupt
        with patch("sys.stderr") as stderr:
            with self.assertRaises(KeyboardInterrupt):
                remote.schedule(3600, fail, stop)
            self.assertNotIn("private failure details", str(stderr.write.call_args_list))
        self.assertEqual(calls, ["run"])

    def test_scheduler_waits_configured_interval_after_success(self):
        def stop(seconds):
            self.assertEqual(seconds, 3600)
            raise KeyboardInterrupt
        with patch("sys.stdout"):
            with self.assertRaises(KeyboardInterrupt):
                remote.schedule(3600, lambda: {"object": "test", "verifiedAt": "now"}, stop)


if __name__ == "__main__":
    unittest.main()
