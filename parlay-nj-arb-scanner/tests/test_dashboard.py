"""Offline tests of scanner-to-dashboard persistence and read-only access."""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from src.arb_alert_bot import init_db, run_once, runtime_path
from src.dashboard_data import read_dashboard
from test_arb_scanner import FakeClient, synthetic_event


class TestDashboard(unittest.TestCase):
    def test_missing_database_does_not_create_one(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "missing.db")
            result = read_dashboard(path)
            self.assertFalse(result["hasDatabase"])
            self.assertEqual(result["summary"]["totalScans"], 0)
            self.assertEqual(result["opportunities"], [])
            self.assertEqual(result["credits"]["state"], "missing")
            self.assertTrue(result["credits"]["blocked"])
            self.assertFalse(os.path.exists(path))

    def test_scan_saved_without_alert_and_snapshot_expires(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            conn = init_db(path)
            try:
                client = FakeClient([synthetic_event(now)],
                                    {"requests_used": 2, "requests_remaining": 998})
                with patch("src.arb_alert_bot.send_discord_alert", return_value=False):
                    run_once(client, conn, webhook_url="", sports=["basketball_nba"], now=now)
                with patch("src.arb_alert_bot._create_client", side_effect=AssertionError("No API calls")):
                    result = read_dashboard(path, now=now)
                self.assertEqual(result["summary"]["totalScans"], 1)
                self.assertEqual(result["summary"]["creditsRemaining"], 998)
                self.assertEqual(result["summary"]["alertsSent"], 0)
                self.assertEqual(len(result["opportunities"]), 1)
                opportunity = result["opportunities"][0]
                self.assertEqual(opportunity["legA"]["stake"], 49.0)
                self.assertEqual(opportunity["legB"]["stake"], 51.0)
                self.assertEqual(opportunity["quoteStatus"], "fresh")
                self.assertEqual(opportunity["realProfit"], 12.20)
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM seen_arbs").fetchone()[0], 0)
                # Original quotes were already 30 seconds old at detection.
                expired = read_dashboard(path, now=now + timedelta(seconds=271))
                self.assertEqual(expired["opportunities"][0]["quoteStatus"], "stale")
                self.assertEqual(expired["opportunities"][0]["freshness"], "fresh")
            finally:
                conn.close()

    def test_schema_v1_upgrades_without_losing_scan_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "test.db")
            conn = init_db(path)
            conn.execute("DROP TABLE observations")
            conn.execute("UPDATE schema_meta SET value='1' WHERE key='schema_version'")
            conn.execute(
                """INSERT INTO scan_runs (ran_at, sport, status, events_found,
                   arbs_detected,new_alerts_sent) VALUES (?,?,?,?,?,?)""",
                ("2026-12-02T21:00:00+00:00", "basketball_nba", "ok", 5, 0, 0),
            )
            conn.commit()
            conn.close()
            conn = init_db(path)
            conn.close()
            result = read_dashboard(path)
            self.assertEqual(result["summary"]["eventsObserved"], 5)
            self.assertEqual(result["opportunities"], [])

    def test_relative_paths_do_not_depend_on_working_directory(self):
        with patch.dict(os.environ, {"ARB_DB_PATH": "arb_scanner.db"}):
            path = runtime_path("ARB_DB_PATH", "arb_scanner.db")
        self.assertTrue(os.path.isabs(path))
        self.assertTrue(path.endswith("parlay-nj-arb-scanner/arb_scanner.db"))


if __name__ == "__main__":
    unittest.main()
