"""All scan controller tests are offline: no SDK, network, or Discord calls."""
import concurrent.futures
import os
import sqlite3
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone
from tests.spending_fixtures import reconcile_usage
from unittest.mock import patch

from src import manual_scan as m


class ManualScanTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {
            "ARB_DB_PATH": os.path.join(self.temp.name, "test.db"),
            "ARB_LOCK_PATH": os.path.join(self.temp.name, "test.lock"),
        })
        self.env.start()
        m.init_db(os.environ["ARB_DB_PATH"]).close()
        self.conn = m.connection()
        reconcile_usage(self.conn)
        self.launches = []
        self.now = time.time()
        self.save_quota(self.now - 1)

    def save_quota(self, now):
        self.conn.execute(
            "INSERT INTO scan_runs(ran_at,sport,credits_remaining) VALUES (?, 'basketball_nba', 500)",
            (datetime.fromtimestamp(now, timezone.utc).isoformat(),),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.env.stop()
        self.temp.cleanup()

    def launch(self, request_id):
        self.launches.append(request_id)
        return os.getpid()

    def reserve(self, request_id=None, now=None):
        return m.reserve(self.conn, request_id or str(uuid.uuid4()), self.launch,
                         now=now or self.now, configured=True)

    def finish(self):
        self.conn.execute("UPDATE dashboard_scan_jobs SET state='succeeded',finished=?", (self.now,))
        self.conn.commit()
        self.save_quota(self.now + 0.001)

    def test_duplicate_id_never_launches_twice_even_after_completion(self):
        key = str(uuid.uuid4())
        self.assertEqual(self.reserve(key)[0], 202)
        self.assertEqual(self.reserve(key)[0], 202)
        self.finish()
        self.assertEqual(self.reserve(key, self.now + m.WINDOW + 1)[0], 202)
        self.assertEqual(self.launches, [key])

    def test_other_submission_conflicts_while_running(self):
        self.reserve()
        self.assertEqual(self.reserve()[0], 409)
        self.assertEqual(len(self.launches), 1)

    def test_limits_survive_restart_and_include_failed_attempts(self):
        for i in range(3):
            self.save_quota(self.now + i * m.COOLDOWN - 0.001)
            self.assertEqual(self.reserve(now=self.now + i * m.COOLDOWN)[0], 202)
            self.conn.execute(
                "UPDATE dashboard_scan_jobs SET state='failed',finished=? WHERE state='queued'",
                (self.now + i * m.COOLDOWN + 0.1,),
            )
            self.conn.commit()
        self.conn.close()
        self.conn = m.connection()
        self.assertEqual(self.reserve(now=self.now + 3 * m.COOLDOWN)[0], 429)
        self.assertEqual(m.status(self.conn, self.now + 3 * m.COOLDOWN)["attemptsRemaining"], 0)
        self.save_quota(self.now + m.WINDOW)
        self.assertEqual(self.reserve(now=self.now + m.WINDOW + 1)[0], 202)

    def test_cooldown_cannot_be_bypassed_by_new_request_id(self):
        self.reserve()
        self.finish()
        self.assertEqual(self.reserve(now=self.now + m.COOLDOWN - 1)[0], 429)
        self.assertEqual(self.reserve(now=self.now + m.COOLDOWN)[0], 202)

    def test_live_external_pid_lock_blocks_launch(self):
        with open(os.environ["ARB_LOCK_PATH"], "w") as handle:
            handle.write(str(os.getpid()))
        self.assertEqual(self.reserve()[0], 409)
        self.assertFalse(self.launches)

    def test_missing_key_fails_without_consuming_attempt(self):
        code, _ = m.reserve(self.conn, str(uuid.uuid4()), self.launch, configured=False)
        self.assertEqual(code, 503)
        self.assertEqual(m.status(self.conn)["attemptsRemaining"], m.DAILY_LIMIT)
        self.assertFalse(self.launches)

    def test_dead_worker_becomes_failed_and_does_not_reset_limits(self):
        self.reserve()
        self.conn.execute("UPDATE dashboard_scan_jobs SET birth='not-this-process'")
        self.conn.commit()
        m.reconcile(self.conn, self.now + 1)
        self.conn.commit()
        self.assertEqual(m.status(self.conn, self.now + 1)["job"]["state"], "failed")
        self.assertEqual(self.reserve(now=self.now + 2)[0], 429)

    def test_simultaneous_connections_reserve_only_one_worker(self):
        def attempt(_):
            conn = m.connection()
            try:
                return m.reserve(conn, str(uuid.uuid4()), self.launch, configured=True)[0]
            finally:
                conn.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            codes = list(pool.map(attempt, range(4)))
        self.assertEqual(codes.count(202), 1)
        self.assertEqual(codes.count(409), 3)
        self.assertEqual(len(self.launches), 1)

    def test_worker_only_uses_fixed_once_no_alerts_command_and_reports_errors(self):
        key = str(uuid.uuid4())
        self.reserve(key)
        with patch.object(m.subprocess, "run") as run:
            run.return_value.returncode = 1
            m.worker(key)
        args, kwargs = run.call_args
        self.assertEqual(args[0][1:], ["src/arb_alert_bot.py", "--once", "--no-alerts", "--dashboard-job", key])
        self.assertEqual(kwargs["env"]["DISCORD_WEBHOOK_URL"], "")
        self.assertEqual(kwargs["timeout"], 180)
        self.assertEqual(m.status(self.conn)["job"]["state"], "failed")
        # No duplicate invocation of a terminal job.
        with patch.object(m.subprocess, "run") as run:
            m.worker(key)
            run.assert_not_called()

    def test_worker_timeout_retains_limits(self):
        key = str(uuid.uuid4())
        self.reserve(key)
        with patch.object(m.subprocess, "run", side_effect=m.subprocess.TimeoutExpired("scanner", 180)):
            m.worker(key)
        self.assertIn("time limit", m.status(self.conn)["job"]["message"])
        self.assertEqual(self.reserve()[0], 429)

    def test_worker_success_requires_saved_success_for_every_sport(self):
        key = str(uuid.uuid4())
        self.reserve(key)

        def fake_scan(*args, **kwargs):
            conn = sqlite3.connect(os.environ["ARB_DB_PATH"])
            from src.arb_alert_bot import _write_scan_run
            from datetime import datetime, timezone
            for sport in m.SPORTS:
                _write_scan_run(conn, datetime.now(timezone.utc), sport, "ok", 0, 0, 0, 1, 99, None)
            conn.close()
            return m.subprocess.CompletedProcess(args, 0)

        with patch.object(m.subprocess, "run", side_effect=fake_scan):
            m.worker(key)
        self.assertEqual(m.status(self.conn)["job"]["state"], "succeeded")


if __name__ == "__main__":
    unittest.main()
