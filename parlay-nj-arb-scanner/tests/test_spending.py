"""Shared spending authority: offline only, no SDK network or Discord calls."""

import concurrent.futures
import json
import os
import sqlite3
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from src import manual_scan as m
from src.arb_alert_bot import SPORTS, init_db, run_once
from src.credit_policy import credit_status
from src.spending import (
    BudgetBlocked, ScanBudget, reconcile_dead, record_reconciliation, reserve_request,
)
from src.spending_status import budget_status, provider_status
from tests.spending_fixtures import reconcile_usage


class FakeClient:
    """Mimics the SDK: quota is only replaced by a successful response."""

    def __init__(self, remaining=480, fail_on=None):
        self._last_quota = SimpleNamespace(requests_used=1, requests_remaining=999, requests_last=1)
        self.remaining, self.fail_on, self.calls = remaining, fail_on, []

    @property
    def last_quota(self):
        return self._last_quota

    def odds(self, sport, **kwargs):
        self.calls.append(sport)
        if sport == self.fail_on:
            raise TimeoutError("read timed out")
        self.remaining -= 2
        self._last_quota = SimpleNamespace(requests_used=1, requests_remaining=self.remaining, requests_last=2)
        return []


class SpendingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "ARB_DB_PATH": os.path.join(self.temp.name, "test.db"),
            "ARB_LOCK_PATH": os.path.join(self.temp.name, "test.lock"),
        })
        self.env.start()
        self.network = patch("socket.socket.connect", side_effect=AssertionError("No network"))
        self.network.start()
        init_db(os.environ["ARB_DB_PATH"]).close()
        self.conn = m.connection()
        self.now = time.time()

    def tearDown(self):
        self.conn.close()
        self.network.stop()
        self.env.stop()
        self.temp.cleanup()

    def clock(self, offset=0):
        # Advancing like a real clock keeps scan windows covering their rows.
        return lambda: time.time() + offset

    def ready(self, remaining=500):
        reconcile_usage(self.conn, observed=self.now - 100, remaining=remaining)

    def scan(self, client, offset=0, source="cli"):
        budget = ScanBudget.admit(self.conn, source, clock=self.clock(offset))
        try:
            run_once(client, self.conn, webhook_url="", budget=budget)
        finally:
            budget.finish()
        return budget

    def count(self, sql, *args):
        return self.conn.execute(sql, args).fetchone()[0]

    def test_unreconciled_or_missing_balance_never_requests(self):
        client = FakeClient()
        with self.assertRaises(BudgetBlocked):
            ScanBudget.admit(self.conn, clock=self.clock())
        reconcile_usage(self.conn, observed=self.now - 100)  # usage only, no balance
        with self.assertRaisesRegex(BudgetBlocked, "No saved provider credit balance"):
            ScanBudget.admit(self.conn, clock=self.clock())
        self.assertEqual(client.calls, [])
        self.assertEqual(self.count("SELECT COUNT(*) FROM spend_scans"), 0)

    def test_every_request_is_recorded_with_actual_cost_and_balance(self):
        self.ready()
        client = FakeClient()
        self.scan(client)
        self.assertEqual(client.calls, SPORTS)
        rows = self.conn.execute("SELECT state,actual_credits,remaining FROM spend_requests ORDER BY created").fetchall()
        self.assertEqual(len(rows), len(SPORTS))
        self.assertTrue(all(r[0] == "succeeded" and r[1] == 2 for r in rows))
        status = provider_status(self.conn, "parlay", self.now + 1)
        self.assertEqual((status["requestsUsed"], status["creditsUsed"], status["requestsReserved"]),
                         (len(SPORTS), 2 * len(SPORTS), 0))
        self.assertEqual(credit_status(self.conn)["remaining"], client.remaining)

    def test_cli_continuous_and_dashboard_share_cooldown_and_daily_limit(self):
        self.ready()
        self.scan(FakeClient())
        with self.assertRaisesRegex(BudgetBlocked, "cooldown"):
            ScanBudget.admit(self.conn, "continuous", clock=self.clock(60))
        code, _ = m.reserve(self.conn, str(uuid.uuid4()), lambda _: os.getpid(),
                            now=self.now + 60, configured=True)
        self.assertEqual(code, 429)
        self.scan(FakeClient(remaining=470), offset=m.COOLDOWN, source="continuous")
        self.scan(FakeClient(remaining=460), offset=2 * m.COOLDOWN)
        with self.assertRaises(BudgetBlocked) as blocked:
            ScanBudget.admit(self.conn, clock=self.clock(3 * m.COOLDOWN))
        self.assertEqual(blocked.exception.code, 429)
        self.assertEqual(budget_status(self.conn, self.now + 3 * m.COOLDOWN)["scansRemaining"], 0)

    def test_monthly_allowance_reserves_whole_scan_before_work(self):
        self.ready()
        with patch.dict(os.environ, {"ARB_PARLAY_MONTHLY_REQUEST_LIMIT": str(len(SPORTS) - 1)}):
            client = FakeClient()
            with self.assertRaisesRegex(BudgetBlocked, "monthly"):
                ScanBudget.admit(self.conn, clock=self.clock())
            self.assertEqual(client.calls, [])
            self.assertEqual(self.count("SELECT COUNT(*) FROM spend_scans"), 0)

    def test_reconciled_usage_counts_toward_monthly_limit(self):
        reconcile_usage(self.conn, observed=self.now - 100, remaining=500, requests=118, credits=10)
        with self.assertRaisesRegex(BudgetBlocked, "monthly"):
            ScanBudget.admit(self.conn, clock=self.clock())

    def test_failed_request_stops_scan_and_blocks_until_reconciled(self):
        self.ready()
        client = FakeClient(fail_on=SPORTS[1])
        budget = self.scan(client)
        self.assertTrue(budget.failed)
        self.assertEqual(client.calls, SPORTS[:2])  # Later sports never requested.
        states = [r[0] for r in self.conn.execute("SELECT state FROM spend_requests ORDER BY created, rowid")]
        self.assertEqual(states, ["succeeded", "failed"])
        # The failed request still counts toward monthly usage.
        self.assertEqual(provider_status(self.conn, "parlay", self.now + 1)["creditsUsed"], 4)
        # The SDK's earlier quota must not be recorded for the failed request.
        self.assertIsNone(self.count("SELECT remaining FROM spend_requests WHERE state='failed'"))
        later = self.clock(m.COOLDOWN + 1)
        self.assertEqual(credit_status(self.conn)["state"], "stale")
        with self.assertRaisesRegex(BudgetBlocked, "outdated or later spending"):
            ScanBudget.admit(self.conn, clock=later)
        # Explicit reconciliation (never automatic) restores trust; it does not reset limits.
        record_reconciliation(self.conn, "parlay", observed=time.time(), requests=10, credits=20,
                              remaining=450, evidence="provider usage page", clock=lambda: time.time() + 1)
        self.assertEqual(budget_status(self.conn, self.now + 60)["scansRemaining"], 2)
        with self.assertRaisesRegex(BudgetBlocked, "cooldown"):
            ScanBudget.admit(self.conn, clock=self.clock(60))

    def test_interrupted_scan_request_becomes_uncertain(self):
        self.ready()
        budget = ScanBudget.admit(self.conn, clock=self.clock())
        request = budget._reserve("parlay", 2, 0)
        self.conn.commit()
        self.conn.execute("UPDATE spend_scans SET birth='dead-process'")
        self.conn.commit()
        self.conn.execute("BEGIN IMMEDIATE")
        reconcile_dead(self.conn, self.now + 5)
        self.conn.commit()
        self.assertEqual(self.count("SELECT state FROM spend_requests WHERE id=?", request), "uncertain")
        self.assertEqual(provider_status(self.conn, "parlay", self.now + 10)["state"], "uncertain")
        with self.assertRaises(BudgetBlocked):
            budget._reserve("parlay", 2, 0)

    def test_killed_cli_scan_recovers_through_documented_cli_workflow(self):
        from src import spending
        self.ready()
        budget = ScanBudget.admit(self.conn, clock=self.clock())
        budget._reserve("parlay", 2, 0)
        self.conn.commit()
        # The CLI process is killed mid-request.
        self.conn.execute("UPDATE spend_scans SET birth='dead-process'")
        self.conn.commit()
        with self.assertRaises(BudgetBlocked):  # Rejected admission still persists cleanup.
            ScanBudget.admit(self.conn, clock=self.clock())
        self.assertEqual(self.count("SELECT state FROM spend_requests"), "uncertain")
        before = budget_status(self.conn, self.now + 1)["scansRemaining"]
        # Documented workflow: status, observe provider usage afterwards, reconcile.
        with patch("builtins.print"):
            self.assertEqual(spending.main(["status"]), 0)
        time.sleep(0.01)
        observed = datetime.now(timezone.utc).isoformat()
        time.sleep(0.01)
        with patch("builtins.print"):
            self.assertEqual(spending.main([
                "reconcile", "--confirm", "--observed-at", observed, "--requests-used", "3",
                "--credits-used", "6", "--remaining", "400", "--evidence", "provider usage page"]), 0)
        self.assertEqual(provider_status(self.conn, "parlay", time.time())["state"], "ready")
        self.assertEqual(budget_status(self.conn, self.now + 1)["scansRemaining"], before)
        with self.assertRaisesRegex(BudgetBlocked, "cooldown"):
            ScanBudget.admit(self.conn, clock=self.clock(60))
        ScanBudget.admit(self.conn, clock=self.clock(m.COOLDOWN + 1)).finish()

    def test_reconcile_rejects_observation_before_interruption_was_closed(self):
        self.ready()
        budget = ScanBudget.admit(self.conn, clock=self.clock())
        budget._reserve("parlay", 2, 0)
        self.conn.commit()
        self.conn.execute("UPDATE spend_scans SET birth='dead-process'")
        self.conn.commit()
        observed = time.time() - 0.5
        with self.assertRaisesRegex(ValueError, "after the last"):
            record_reconciliation(self.conn, "parlay", observed=observed, requests=1, credits=2,
                                  remaining=10, evidence="page")
        # Cleanup persisted even though the checkpoint was rejected.
        self.assertEqual(self.count("SELECT state FROM spend_requests"), "uncertain")

    def test_scan_cannot_exceed_its_reservation(self):
        self.ready()
        budget = ScanBudget.admit(self.conn, clock=self.clock())
        client = FakeClient()
        for sport in SPORTS:
            budget.parlay_odds(client, sport)
        with self.assertRaisesRegex(BudgetBlocked, "reserved"):
            budget.parlay_odds(client, "retry")
        self.assertEqual(len(client.calls), len(SPORTS))

    def test_concurrent_admissions_allow_one_scan(self):
        self.ready()

        def attempt(_):
            conn = m.connection()
            try:
                ScanBudget.admit(conn, clock=self.clock())
                return "ok"
            except BudgetBlocked:
                return "blocked"
            finally:
                conn.close()

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(attempt, range(4)))
        self.assertEqual(results.count("ok"), 1)

    def test_dashboard_worker_claims_without_double_counting(self):
        self.ready()
        key = str(uuid.uuid4())
        code, _ = m.reserve(self.conn, key, lambda _: os.getpid(), now=self.now, configured=True)
        self.assertEqual(code, 202)
        self.assertEqual(budget_status(self.conn, self.now)["scansRemaining"], 2)
        # A CLI process (not launched by this worker) cannot use the reservation.
        with self.assertRaises(BudgetBlocked):
            ScanBudget.claim_dashboard(self.conn, key, clock=self.clock(1))
        self.conn.execute("UPDATE dashboard_scan_jobs SET state='running',pid=?,birth=? WHERE id=?",
                          (os.getppid(), m.process_birth(os.getppid()), key))
        self.conn.commit()
        budget = ScanBudget.claim_dashboard(self.conn, key, clock=self.clock(1))
        run_once(FakeClient(), self.conn, webhook_url="", budget=budget)
        budget.finish()
        self.assertEqual(budget_status(self.conn, self.now + 2)["scansRemaining"], 2)
        self.assertEqual(self.count("SELECT COUNT(*) FROM spend_scans"), 1)
        self.assertEqual(self.count("SELECT COUNT(DISTINCT scan_id) FROM spend_requests"), 1)
        # A reservation cannot be claimed twice.
        with self.assertRaises(BudgetBlocked):
            ScanBudget.claim_dashboard(self.conn, key, clock=self.clock(3))

    def test_unclaimed_dashboard_reservation_expires_without_spending(self):
        self.ready()
        key = str(uuid.uuid4())
        m.reserve(self.conn, key, lambda _: os.getpid(), now=self.now, configured=True)
        self.conn.execute("BEGIN IMMEDIATE")
        reconcile_dead(self.conn, self.now + 120)
        self.conn.commit()
        self.assertEqual(self.count("SELECT state FROM spend_scans WHERE id=?", key), "failed")
        self.assertEqual(budget_status(self.conn, self.now + 120)["scansRemaining"], 2)

    def test_reconciliation_before_restore_is_not_trusted(self):
        self.ready()
        self.conn.execute("INSERT OR REPLACE INTO schema_meta(key,value) VALUES ('last_restore',?)",
                          (json.dumps({"restoredAt": "2099-01-01T00:00:00+00:00"}),))
        self.conn.commit()
        self.assertEqual(provider_status(self.conn, "parlay", self.now)["state"], "reconcile")
        with self.assertRaises(BudgetBlocked):
            ScanBudget.admit(self.conn, clock=self.clock())

    def test_reconciliation_validation(self):
        for kwargs in (dict(remaining=None), dict(evidence=" "), dict(requests=-1)):
            args = dict(observed=time.time() - 1, requests=1, credits=2, remaining=10, evidence="page")
            args.update(kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                record_reconciliation(self.conn, "parlay", **args)
        with self.assertRaises(ValueError):
            record_reconciliation(self.conn, "parlay", observed=time.time() + 60, requests=1,
                                  credits=2, remaining=10, evidence="page")

    def test_gemini_is_disabled_by_default(self):
        with self.assertRaisesRegex(BudgetBlocked, "disabled"):
            reserve_request(self.conn, "gemini", tokens=100)
        with patch.dict(os.environ, {"ARB_GEMINI_MONTHLY_REQUEST_LIMIT": "2",
                                     "ARB_GEMINI_MONTHLY_TOKEN_LIMIT": "1000",
                                     "ARB_GEMINI_MONTHLY_ESTIMATED_COST_MICROS": "1000000",
                                     "ARB_GEMINI_ESTIMATED_COST_MICROS_PER_CALL": "10000"}):
            with self.assertRaises(BudgetBlocked):  # still needs reconciliation
                reserve_request(self.conn, "gemini", tokens=100)
            self.conn.execute("""INSERT INTO spend_reconciliations(provider,recorded,observed,month,requests,
                credits,tokens,remaining,evidence,legacy_scan_id) VALUES ('gemini',?,?,?,0,0,0,NULL,'t',0)""",
                              (self.now - 10, self.now - 10, time.strftime("%Y-%m", time.gmtime(self.now - 10))))
            self.conn.commit()
            reserve_request(self.conn, "gemini", tokens=600)
            with self.assertRaisesRegex(BudgetBlocked, "active|uncertain"):
                reserve_request(self.conn, "gemini", tokens=600)

    def test_gemini_requires_a_positive_per_call_cost_estimate(self):
        with patch.dict(os.environ, {"ARB_GEMINI_MONTHLY_REQUEST_LIMIT": "2",
                                     "ARB_GEMINI_MONTHLY_TOKEN_LIMIT": "1000",
                                     "ARB_GEMINI_MONTHLY_ESTIMATED_COST_MICROS": "1000000",
                                     "ARB_GEMINI_ESTIMATED_COST_MICROS_PER_CALL": "0"}):
            status = provider_status(self.conn, "gemini", self.now)
        self.assertTrue(status["blocked"])
        self.assertEqual(status["state"], "disabled")
        self.assertIn("per-call cost estimate", status["message"])

    def test_previous_schema_upgrades_and_stays_blocked(self):
        path = os.path.join(self.temp.name, "old.db")
        init_db(path).close()
        raw = sqlite3.connect(path)
        for table in ("spend_scans", "spend_requests", "spend_reconciliations"):
            raw.execute(f"DROP TABLE {table}")
        raw.execute("UPDATE schema_meta SET value='5' WHERE key='schema_version'")
        raw.commit()
        raw.close()
        conn = init_db(path, allow_create=False)
        try:
            self.assertEqual(provider_status(conn, "parlay", self.now)["state"], "reconcile")
            with self.assertRaises(BudgetBlocked):
                ScanBudget.admit(conn, clock=self.clock())
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
