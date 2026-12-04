"""Off-machine backup drills: synthetic store, in-memory cloud, blocked sockets."""

import fcntl
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from subprocess import CompletedProcess
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from src.arb_alert_bot import init_db
from src import store_backup_remote as remote
from src.store_backup import inspect_backup
from src.backup_health import backup_health, health_path, timestamp, GRACE_SECONDS


class RemoteBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "source.db"
        env = patch.dict(os.environ, {"ARB_DB_PATH": str(self.database), "ARB_BACKUP_INTERVAL_SECONDS": "3600"})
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

    def storage(self, action, name=None, path=None):
        self.calls.append((action, name))
        if action == "list":
            return json.dumps(sorted(key for key in self.cloud if key.endswith(".verified.json")))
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

    def test_transport_surfaces_only_allowlisted_r2_diagnostics(self):
        result = CompletedProcess(
            ["node"], 1, stdout=b"",
            stderr=b"Private R2 storage-access failed (403). Check R2 configuration and scoped bucket access.\n",
        )
        with patch.object(remote.subprocess, "run", return_value=result):
            with self.assertRaises(remote.BackupTransportError) as caught:
                remote.transport("upload", "scanner-20261204T000000000000Z-" + "a" * 32 + ".sqlite3", self.database)
        self.assertEqual(caught.exception.operation, "upload")
        self.assertEqual(caught.exception.phase, "storage-access")
        self.assertEqual(caught.exception.code, "403")
        self.assertIsNone(caught.exception.request_id)
        self.assertNotIn("scoped bucket access", str(caught.exception))

        unsafe = CompletedProcess(["node"], 1, stdout=b"", stderr=b"secret credential-value")
        with patch.object(remote.subprocess, "run", return_value=unsafe):
            with self.assertRaises(remote.BackupTransportError) as caught:
                remote.transport("list")
        self.assertEqual(caught.exception.phase, "unrecognized-output")
        self.assertEqual(caught.exception.code, "unclassified-output")
        self.assertNotIn("credential-value", str(caught.exception))

        with patch.object(remote.subprocess, "run", return_value=CompletedProcess(
            ["node"], 1, stdout=b"",
            stderr=(
                b"Harmless runtime warning.\n"
                b"Private R2 storage-access failed (403). "
                b"Check R2 configuration and scoped bucket access.\n"
                b"Untrusted provider detail.\n"
            ),
        )):
            with self.assertRaises(remote.BackupTransportError) as caught:
                remote.transport("upload")
        self.assertEqual(caught.exception.phase, "storage-access")
        self.assertEqual(caught.exception.code, "403")

        referenced = CompletedProcess(
            ["node"], 1, stdout=b"",
            stderr=(
                b"Private R2 storage-access failed (400-invalid-argument). "
                b"Check R2 configuration and scoped bucket access.\n"
                b"Private R2 request reference R2REQREF123456789.\n"
            ),
        )
        with patch.object(remote.subprocess, "run", return_value=referenced):
            with self.assertRaises(remote.BackupTransportError) as caught:
                remote.transport("upload")
        self.assertEqual(caught.exception.request_id, "R2REQREF123456789")

        unsafe_reference = CompletedProcess(
            ["node"], 1, stdout=b"",
            stderr=(
                b"Private R2 storage-access failed (400-invalid-argument). "
                b"Check R2 configuration and scoped bucket access.\n"
                b"Private R2 request reference SYNTHETIC_SECRET_KEY.\n"
            ),
        )
        with patch.object(remote.subprocess, "run", return_value=unsafe_reference):
            with self.assertRaises(remote.BackupTransportError) as caught:
                remote.transport("upload")
        self.assertIsNone(caught.exception.request_id)

        with patch.object(remote.subprocess, "run", return_value=CompletedProcess(
            ["node"], 1, stdout=b"",
            stderr=(
                b"Private R2 storage-access failed (400-invalid-argument). "
                b"Check R2 configuration and scoped bucket access.\n"
                b"Private R2 error message: InvalidArgument for VALUE_REDACTED.\n"
            ),
        )):
            with self.assertRaises(remote.BackupTransportError) as caught:
                remote.transport("upload")
        self.assertEqual(caught.exception.message, "InvalidArgument for VALUE_REDACTED.")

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
        receipt_path = Path(str(target) + ".verified.json")
        self.assertEqual(json.loads(receipt_path.read_text()), first)
        self.assertEqual(receipt_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(remote.fingerprint(self.database), original)
        self.assertFalse(list((self.root / "backups").glob(".upload-*")))
        self.assertEqual(json.loads((self.root / "backups/last-verified.json").read_text()), second)

    def test_failed_local_verification_never_uploads(self):
        with patch.object(remote, "backup", side_effect=RuntimeError("bad source")):
            with self.assertRaises(RuntimeError):
                self.run_backup()
        self.assertEqual(self.calls, [])
        self.assertEqual(backup_health(self.database)["state"], "verification-failed")

    def test_changed_snapshot_before_upload_is_rejected(self):
        with patch.object(remote, "inspect_backup", side_effect=RuntimeError("changed")):
            with self.assertRaises(RuntimeError):
                self.run_backup()
        self.assertEqual(self.calls, [])
        self.assertEqual(backup_health(self.database)["state"], "verification-failed")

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
        health = backup_health(self.database)
        self.assertEqual(health["state"], "storage-copy-failed")
        self.assertEqual(health["lastVerifiedAt"], first["verifiedAt"])
        self.run_backup()
        self.assertEqual(backup_health(self.database)["state"], "healthy")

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
        health = backup_health(self.database)
        self.assertEqual(health["state"], "verification-failed")
        self.assertEqual(health["lastVerifiedAt"], first["verifiedAt"])
        # No successful time is advanced by a corrupt snapshot; a new good backup repairs health.
        old = timestamp(first["verifiedAt"]) + 3600 + GRACE_SECONDS + 1
        health = backup_health(self.database, now=old)
        self.assertEqual(health["state"], "verification-failed")
        self.assertTrue(health["overdue"])
        self.run_backup()
        self.assertEqual(backup_health(self.database)["state"], "healthy")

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
        self.assertEqual(backup_health(self.database)["state"], "storage-copy-failed")

    def test_overlapping_backup_skips_without_touching_storage(self):
        lock = self.database.with_name(self.database.name + ".backup.lock")
        with lock.open("w") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertIn("skipped", self.run_backup())
        self.assertFalse(self.cloud)
        self.assertEqual(backup_health(self.database)["state"], "missing")
        self.assertIn("object", self.run_backup())  # Lock remains reusable.

    def test_health_missing_is_read_only_even_when_store_missing(self):
        self.database.unlink()
        before = set(self.root.iterdir())
        self.assertEqual(backup_health(self.database)["state"], "missing")
        self.assertEqual(set(self.root.iterdir()), before)
        self.assertFalse(self.calls)

    def test_health_stale_boundary_and_successful_recovery(self):
        first = self.run_backup()
        success = timestamp(first["verifiedAt"])
        due = success + 3600
        fresh = backup_health(self.database, now=due + GRACE_SECONDS)
        self.assertEqual(fresh["state"], "healthy")
        self.assertEqual(timestamp(fresh["nextExpectedAt"]), due)
        stale = backup_health(self.database, now=due + GRACE_SECONDS + 1)
        self.assertEqual(stale["state"], "stale")
        self.assertTrue(stale["overdue"])
        self.assertEqual(stale["snapshotCreatedAt"], first["snapshot"]["createdAt"])
        self.run_backup()
        self.assertEqual(backup_health(self.database)["state"], "healthy")
        self.assertEqual(health_path(self.database).stat().st_mode & 0o777, 0o600)

    def test_health_metadata_corruption_is_sanitized_and_repaired(self):
        for content in ("private-provider-error", "[]", '{"format":1}', '{"format":2}'):
            with self.subTest(content=content):
                health_path(self.database).write_text(content)
                health = backup_health(self.database)
                self.assertEqual(health["state"], "verification-failed")
                self.assertNotIn(content, json.dumps(health))
        self.run_backup()
        health = backup_health(self.database)
        self.assertEqual(health["state"], "healthy")
        # Public health is an allowlist, not an upload receipt/manifest.
        serialized = json.dumps(health)
        for private in ("sha256", "tables", "object", str(self.root), "credits", "historical"):
            self.assertNotIn(private, serialized)

    def test_health_uses_current_interval_and_fails_closed_on_bad_config(self):
        first = self.run_backup()
        with patch.dict(os.environ, {"ARB_BACKUP_INTERVAL_SECONDS": "300"}):
            health = backup_health(self.database, now=timestamp(first["verifiedAt"]) + 601)
            self.assertEqual(health["expectedIntervalSeconds"], 300)
            self.assertEqual(health["state"], "stale")
        for invalid in ("bad", "299", "86401"):
            with patch.dict(os.environ, {"ARB_BACKUP_INTERVAL_SECONDS": invalid}):
                self.assertEqual(backup_health(self.database)["state"], "unavailable")

    def test_health_handles_unreadable_and_future_metadata(self):
        first = self.run_backup()
        self.assertEqual(backup_health(self.database, now=0)["state"], "verification-failed")
        with patch("src.backup_health.read_record", side_effect=PermissionError):
            self.assertEqual(backup_health(self.database)["state"], "unavailable")
        self.assertEqual(backup_health(self.database)["lastVerifiedAt"], first["verifiedAt"])

    def test_success_for_another_store_in_same_directory_does_not_hide_missing(self):
        self.run_backup()
        other = self.root / "other.db"
        self.assertEqual(backup_health(other)["state"], "missing")
        self.assertFalse(other.exists())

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
                self.assertFalse(Path(str(target) + ".verified.json").exists())
                self.cloud[key] = original

    def test_export_latest_uses_receipt_listing_and_saves_verified_pair(self):
        first = self.run_backup()
        latest = self.run_backup()
        export_dir = self.root / "recovery-export"
        name, receipt = remote.export_latest(export_dir, self.storage)
        self.assertEqual(name, latest["object"])
        self.assertEqual(receipt, latest)
        snapshot_path = export_dir / name
        receipt_path = Path(str(snapshot_path) + ".verified.json")
        self.assertEqual(inspect_backup(snapshot_path), latest["snapshot"])
        self.assertEqual(json.loads(receipt_path.read_text()), latest)
        self.assertEqual(snapshot_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(receipt_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(export_dir.stat().st_mode & 0o777, 0o700)
        self.assertIn(("list", None), self.calls)
        self.assertIn(("download", name + ".verified.json"), self.calls)
        self.assertIn(("download", name), self.calls)
        self.assertNotEqual(name, first["object"])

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

    def test_transport_child_output_is_not_relayed_on_failure(self):
        synthetic_private = (
            "Authorization: Bearer SYNTHETIC_ACCESS_TOKEN "
            "X-Goog-Signature=SYNTHETIC_SIGNATURE "
            "https://storage.invalid/object?X-Goog-Credential=SYNTHETIC_CREDENTIAL "
            "/synthetic/private/database.sqlite3"
        )
        child = type("FakeChild", (), {
            "returncode": 17,
            "stdout": f"child stdout {synthetic_private}".encode(),
            "stderr": f"child stderr {synthetic_private}".encode(),
        })()
        stdout = io.StringIO()
        stderr = io.StringIO()
        with patch.object(sys, "argv", ["store_backup_remote", "list"]), \
             patch.object(remote.subprocess, "run", return_value=child), \
             redirect_stdout(stdout), redirect_stderr(stderr), \
             self.assertRaises(SystemExit) as raised:
            remote.main()

        self.assertEqual(raised.exception.code, 1)
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(stderr.getvalue(),
                         "Backup operation failed. Check the store, private storage access and destination; no restore or scan was performed.\n")
        for private in ("SYNTHETIC_ACCESS_TOKEN", "SYNTHETIC_SIGNATURE",
                        "SYNTHETIC_CREDENTIAL", "storage.invalid",
                        "/synthetic/private/database.sqlite3", "child stdout",
                        "child stderr"):
            self.assertNotIn(private, stdout.getvalue() + stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
