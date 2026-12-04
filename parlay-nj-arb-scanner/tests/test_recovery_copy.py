import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from src import backup_health, recovery_copy


class RecoveryCopyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "offsite-copy-verification.json"

    @staticmethod
    def epoch(value):
        return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp()

    def test_missing_record_is_an_independent_notice(self):
        status = recovery_copy.offsite_copy_status(path=self.path, now=self.epoch("2026-12-04"))
        self.assertEqual(status["state"], "missing")
        self.assertEqual(status["staleAfterDays"], 90)
        self.assertIsNone(status["verifiedOn"])
        self.assertFalse(self.path.exists())

    def test_record_stores_only_dates_and_becomes_stale_after_90_days(self):
        current = recovery_copy.record_verification(
            "2026-12-04", "2026-11-30", path=self.path, today=date(2026, 12, 4))
        self.assertEqual(current["state"], "verified")
        self.assertEqual(current["verifiedOn"], "2026-12-04")
        self.assertEqual(current["snapshotDate"], "2026-11-30")
        self.assertEqual(current["ageDays"], 4)
        self.assertEqual(json.loads(self.path.read_text()), {
            "format": 1, "snapshotDate": "2026-11-30", "verifiedOn": "2026-12-04"})
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

        recovery_copy.record_verification(
            "2026-12-04", "2026-12-04", path=self.path, today=date(2026, 12, 4))
        exactly_ninety_days = recovery_copy.offsite_copy_status(
            path=self.path, now=self.epoch("2027-03-04"))
        self.assertEqual(exactly_ninety_days["state"], "verified")
        older = recovery_copy.offsite_copy_status(
            path=self.path, now=self.epoch("2027-03-05"))
        self.assertEqual(older["state"], "stale")
        self.assertEqual(older["ageDays"], 91)
        self.assertIn("90 days", older["message"])

    def test_recent_verification_does_not_hide_an_old_snapshot(self):
        recovery_copy.record_verification(
            "2026-12-04", "2026-09-01", path=self.path, today=date(2026, 12, 4))
        status = recovery_copy.offsite_copy_status(path=self.path, now=self.epoch("2026-12-04"))
        self.assertEqual(status["state"], "stale")
        self.assertEqual(status["verifiedOn"], "2026-12-04")
        self.assertEqual(status["ageDays"], 94)

    def test_invalid_dates_and_extra_private_fields_are_rejected_or_sanitized(self):
        for verified, snapshot in (
            ("2026-02-30", "2026-02-01"),
            ("2026-12-05", "2026-12-06"),
            ("2026-12-05", "2026-12-04"),
        ):
            with self.subTest(verified=verified, snapshot=snapshot):
                with self.assertRaises(ValueError):
                    recovery_copy.record_verification(
                        verified, snapshot, path=self.path, today=date(2026, 12, 4))

        self.path.write_text(json.dumps({
            "format": 1, "verifiedOn": "2026-12-04", "snapshotDate": "2026-12-03",
            "account": "private detail",
        }))
        status = recovery_copy.offsite_copy_status(path=self.path, now=self.epoch("2026-12-04"))
        self.assertEqual(status["state"], "unavailable")
        self.assertNotIn("private detail", json.dumps(status))

    def test_offsite_warning_does_not_change_primary_backup_health(self):
        recovery_copy.record_verification(
            "2026-01-01", "2026-01-01", path=self.path, today=date(2026, 1, 1))
        database = Path(self.temp.name) / "missing.db"
        verified = "2026-12-04T00:00:00+00:00"
        backup_health.health_path(database).write_text(json.dumps({
            "format": 1, "lastAttemptAt": verified, "failure": None,
            "lastSuccess": {"verifiedAt": verified, "snapshotCreatedAt": verified},
        }))
        with patch.object(recovery_copy, "STATUS_PATH", self.path):
            primary = backup_health.backup_health(
                database, now=self.epoch("2026-12-04"))
        self.assertEqual(primary["state"], "healthy")
        self.assertEqual(primary["offsiteCopy"]["state"], "stale")
        self.assertEqual(primary["offsiteCopy"]["ageDays"], 337)


if __name__ == "__main__":
    unittest.main()
