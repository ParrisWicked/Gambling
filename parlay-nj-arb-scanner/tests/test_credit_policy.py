"""Exercise the credit guard with local fixtures only; all network is forbidden."""

import os
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from tests.spending_fixtures import reconcile_usage
from unittest.mock import Mock, patch

from src import manual_scan
from src.credit_policy import credit_status
from src.dashboard_data import read_dashboard


class CreditPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "scanner.db")
        self.env = patch.dict(os.environ, {
            "ARB_DB_PATH": self.path,
            "ARB_LOCK_PATH": os.path.join(self.temp.name, "scanner.lock"),
            "ARB_CREDIT_WARNING_THRESHOLD": "100",
            "ARB_CREDIT_RESERVE": "20",
            "ARB_SCAN_ESTIMATED_CREDITS": "8",
            "ARB_CREDIT_MAX_AGE_SECONDS": "86400",
        })
        self.env.start()
        self.network = patch("socket.socket.connect", side_effect=AssertionError("No network"))
        self.network.start()
        manual_scan.init_db(self.path).close()
        self.conn = manual_scan.connection()
        reconcile_usage(self.conn)
        self.now = datetime.now(timezone.utc)
        self.launch = Mock(return_value=os.getpid())

    def tearDown(self):
        self.conn.close()
        self.network.stop()
        self.env.stop()
        self.temp.cleanup()

    def save(self, balance, recorded=None):
        self.conn.execute(
            "INSERT INTO scan_runs(ran_at,sport,credits_remaining) VALUES (?, 'basketball_nba', ?)",
            (recorded if recorded is not None else (self.now - timedelta(seconds=1)).isoformat(), balance),
        )
        self.conn.commit()

    def start(self, key=None):
        return manual_scan.reserve(
            self.conn, key or str(uuid.uuid4()), self.launch,
            now=self.now.timestamp(), configured=True,
        )

    def assert_rejected(self, state):
        self.assertEqual(credit_status(self.conn, self.now)["state"], state)
        code, body = self.start()
        self.assertEqual(code, 409)
        self.assertIn("error", body)
        self.launch.assert_not_called()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM dashboard_scan_jobs").fetchone()[0], 0)
        status = manual_scan.status(self.conn, self.now.timestamp())
        self.assertNotIn("attemptsRemaining", status)
        self.assertNotIn("nextAllowedAt", status)

    def test_missing_balance_and_empty_history_fail_closed_without_spending(self):
        self.assert_rejected("missing")
        self.save(None)
        self.assert_rejected("missing")

    def test_latest_missing_balance_does_not_reuse_old_high_balance(self):
        self.save(1000)
        self.save(None)
        self.assert_rejected("missing")
        self.assertIsNone(read_dashboard(self.path, self.now)["credits"]["remaining"])

    def test_invalid_balances_fail_closed(self):
        for balance in (-1, "unavailable", 1.5):
            with self.subTest(balance=balance):
                self.save(balance)
                self.assert_rejected("missing")

    def test_expired_unknown_and_future_timestamps_fail_closed(self):
        for recorded in (
            (self.now - timedelta(seconds=86400)).isoformat(),
            (self.now - timedelta(days=2)).isoformat(),
            "invalid timestamp",
            (self.now + timedelta(seconds=1)).isoformat(),
        ):
            with self.subTest(recorded=recorded):
                self.save(500, recorded)
                self.assert_rejected("stale")

    def test_warning_includes_estimated_spend_and_allows_explicit_scan(self):
        self.save(108)
        credits = credit_status(self.conn, self.now)
        self.assertEqual(credits["state"], "low")
        self.assertEqual(credits["estimatedRemainingAfterScan"], 100)
        self.assertFalse(credits["blocked"])
        self.assertEqual(self.start()[0], 202)
        self.launch.assert_called_once()

    def test_healthy_balance_and_freshness_boundary(self):
        self.save(500, (self.now - timedelta(seconds=86399)).isoformat())
        credits = credit_status(self.conn, self.now)
        self.assertEqual(credits["state"], "ok")
        self.assertEqual(credits["ageSeconds"], 86399)
        self.assertEqual(credits["estimatedRemainingAfterScan"], 492)
        self.assertFalse(credits["blocked"])

    def test_zero_thresholds_are_valid_but_still_protect_estimated_cost(self):
        with patch.dict(os.environ, {"ARB_CREDIT_WARNING_THRESHOLD": "0", "ARB_CREDIT_RESERVE": "0"}):
            self.save(7)
            self.assert_rejected("reserve")
            self.save(8)
            self.assertFalse(credit_status(self.conn, self.now)["blocked"])
            self.assertEqual(self.start()[0], 202)

    def test_reserve_boundaries_include_zero_balance(self):
        for remaining in (0, 20, 27):
            self.save(remaining)
            self.assert_rejected("reserve")
        self.save(28)
        self.assertEqual(credit_status(self.conn, self.now)["estimatedRemainingAfterScan"], 20)
        self.assertEqual(self.start()[0], 202)

    def test_server_rechecks_balance_changed_after_status(self):
        self.save(500)
        self.assertFalse(manual_scan.status(self.conn, self.now.timestamp())["credits"]["blocked"])
        self.save(1)
        self.assert_rejected("reserve")

    def test_request_id_replay_never_spends_again_after_balance_drops(self):
        self.save(500)
        key = str(uuid.uuid4())
        self.assertEqual(self.start(key)[0], 202)
        self.save(0)
        self.assertEqual(self.start(key)[0], 202)
        self.launch.assert_called_once()

    def test_unrecorded_spend_keeps_failed_attempt_and_pauses_future_scans(self):
        self.save(500)
        key = str(uuid.uuid4())
        self.assertEqual(self.start(key)[0], 202)
        # The worker's scanner claimed the reservation, sent a request and died.
        self.conn.execute("UPDATE dashboard_scan_jobs SET state='failed'")
        self.conn.execute("UPDATE spend_scans SET state='failed',finished=? WHERE id=?",
                          (self.now.timestamp() + 1, key))
        self.conn.execute(
            "INSERT INTO spend_requests(id,scan_id,provider,created,state,credits,tokens) "
            "VALUES ('r1',?,'parlay',?,'uncertain',2,0)", (key, self.now.timestamp() + 1))
        self.conn.commit()
        later = self.now + timedelta(seconds=2)
        credits = credit_status(self.conn, later)
        self.assertEqual(credits["state"], "stale")
        self.assertTrue(credits["blocked"])
        code, _ = manual_scan.reserve(
            self.conn, str(uuid.uuid4()), self.launch, now=later.timestamp(), configured=True,
        )
        self.assertEqual(code, 409)
        self.assertTrue(manual_scan.status(self.conn, later.timestamp())["budget"]["providers"][0]["blocked"])
        self.assertEqual(self.launch.call_count, 1)

    def test_dashboard_and_controller_share_readonly_policy(self):
        self.save(80)
        with open(self.path, "rb") as store:
            before = store.read()
        dashboard = read_dashboard(self.path, self.now)
        current = manual_scan.status(self.conn, self.now.timestamp())
        self.assertEqual(dashboard["credits"], current["credits"])
        with open(self.path, "rb") as store:
            self.assertEqual(store.read(), before)

    def test_partial_failed_scan_requires_quota_newer_than_its_finish(self):
        self.save(500)
        key = str(uuid.uuid4())
        self.assertEqual(self.start(key)[0], 202)
        # One sport saves a healthy balance, then a later request spends credits
        # and the worker times out without a corresponding saved response.
        partial = self.now + timedelta(seconds=10)
        finished = self.now + timedelta(seconds=manual_scan.TIMEOUT)
        self.conn.execute("UPDATE spend_scans SET state='running',pid=1 WHERE id=?", (key,))
        self.conn.execute(
            "INSERT INTO spend_requests(id,scan_id,provider,created,finished,state,credits,tokens,remaining) "
            "VALUES ('ok',?,'parlay',?,?,'succeeded',2,0,100)", (key, partial.timestamp() - 1, partial.timestamp()))
        self.conn.execute(
            "INSERT INTO spend_requests(id,scan_id,provider,created,state,credits,tokens) "
            "VALUES ('lost',?,'parlay',?,'in_flight',2,0)", (key, partial.timestamp() + 1))
        self.conn.execute(
            "UPDATE dashboard_scan_jobs SET state='failed',finished=? WHERE id=?",
            (finished.timestamp(), key),
        )
        self.conn.commit()
        later = self.now + timedelta(seconds=manual_scan.TIMEOUT + 1)
        code, _ = manual_scan.reserve(
            self.conn, str(uuid.uuid4()), self.launch, now=later.timestamp(), configured=True,
        )
        # The dead scanner's in-flight request is now uncertain.
        self.assertEqual(code, 409)
        credits = credit_status(self.conn, later)
        self.assertEqual(credits["state"], "stale")
        self.assertEqual(credits["remaining"], 100)
        self.assertTrue(credits["blocked"])
        self.assertEqual(self.conn.execute("SELECT state FROM spend_requests WHERE id='lost'").fetchone()[0], "uncertain")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM dashboard_scan_jobs").fetchone()[0], 1)
        self.assertTrue(manual_scan.status(self.conn, later.timestamp())["budget"]["providers"][0]["blocked"])
        self.assertEqual(self.launch.call_count, 1)
        # Replaying the accepted ID remains safe and does not launch a worker.
        self.assertEqual(manual_scan.reserve(
            self.conn, key, self.launch, now=later.timestamp(), configured=True,
        )[0], 202)
        self.assertEqual(self.launch.call_count, 1)
        # A legacy row written during the failed scan cannot re-establish trust.
        self.save(100, finished.isoformat())
        self.assertTrue(credit_status(self.conn, later)["blocked"])
        # Only an audited operator reconciliation observed after the failure can.
        from src.spending import record_reconciliation
        with self.assertRaises(ValueError):
            record_reconciliation(self.conn, "parlay", observed=partial.timestamp(), requests=5, credits=10,
                                  remaining=100, evidence="dashboard", clock=lambda: later.timestamp() + 5)
        record_reconciliation(self.conn, "parlay", observed=later.timestamp() + 2, requests=5, credits=10,
                              remaining=100, evidence="provider dashboard", clock=lambda: later.timestamp() + 5)
        after = later + timedelta(seconds=10)
        self.assertFalse(credit_status(self.conn, after)["blocked"])
        self.assertEqual(manual_scan.reserve(
            self.conn, str(uuid.uuid4()), self.launch, now=after.timestamp(), configured=True,
        )[0], 202)
        self.assertEqual(self.launch.call_count, 2)

    def test_configured_thresholds_cost_and_age_are_used(self):
        self.save(60)
        with patch.dict(os.environ, {
            "ARB_CREDIT_WARNING_THRESHOLD": "50", "ARB_CREDIT_RESERVE": "40",
            "ARB_SCAN_ESTIMATED_CREDITS": "21", "ARB_CREDIT_MAX_AGE_SECONDS": "10",
        }):
            self.assert_rejected("reserve")
            self.assertEqual(credit_status(self.conn, self.now + timedelta(seconds=10))["state"], "stale")

    def test_invalid_configuration_never_launches(self):
        self.save(500)
        for name, value in (
            ("ARB_CREDIT_RESERVE", "-1"), ("ARB_SCAN_ESTIMATED_CREDITS", "0"),
            ("ARB_CREDIT_WARNING_THRESHOLD", "1.5"), ("ARB_CREDIT_MAX_AGE_SECONDS", "0"),
            ("ARB_CREDIT_RESERVE", "101"), ("ARB_CREDIT_RESERVE", "999999999999999"),
            ("ARB_SCAN_ESTIMATED_CREDITS", ""), ("ARB_CREDIT_RESERVE", "NaN"),
        ):
            with self.subTest(name=name, value=value), patch.dict(os.environ, {name: value}):
                with self.assertRaises(ValueError):
                    self.start()
                self.assertFalse(self.conn.in_transaction)
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
