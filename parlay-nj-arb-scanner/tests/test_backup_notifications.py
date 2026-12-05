"""Offline operator notification drills. No odds, cloud or real webhooks."""

import contextlib
import fcntl
import io
import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import Mock, patch

from src import backup_notifications as alerts, backup_watchdog as watchdog
from src import store_backup_remote as remote
from src.arb_alert_bot import init_db
from src.backup_health import backup_health, timestamp, GRACE_SECONDS


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.database = self.root / "source.db"
        self.state = self.root / "alert.notifications.json"
        self.destination = "https://notify.invalid/private-test-token"
        env = patch.dict(os.environ, {
            "ARB_DB_PATH": str(self.database), "ARB_BACKUP_ALERTS_ENABLED": "true",
            "ARB_BACKUP_ALERT_WEBHOOK_URL": self.destination,
            "ARB_BACKUP_INTERVAL_SECONDS": "3600", "ARB_WATCHDOG_ENABLED": "true",
            "ARB_WATCHDOG_WEBHOOK_URL": self.destination,
            "ARB_WATCHDOG_HEALTH_URL": "https://scanner.invalid/api/healthz",
            "ARB_WATCHDOG_STATE_FILE": str(self.state),
            "ARB_WATCHDOG_HEARTBEAT_ENABLED": "false",
            "ARB_WATCHDOG_HEARTBEAT_URL": "https://deadman.invalid/check-in/private-token",
        })
        env.start()
        self.addCleanup(env.stop)
        net = patch("socket.socket.connect", side_effect=AssertionError("No network allowed"))
        net.start()
        self.addCleanup(net.stop)
        self.send = Mock()

    def notify(self, state, **kwargs):
        return alerts.notify(state, self.state, self.destination, send=self.send, **kwargs)

    def test_disabled_is_no_io_and_never_reuses_observation_webhook(self):
        for value in ("", "false", "TRUE", "1"):
            with patch.dict(os.environ, {"ARB_BACKUP_ALERTS_ENABLED": value,
                                       "ARB_WATCHDOG_ENABLED": value,
                                       "DISCORD_WEBHOOK_URL": self.destination}):
                with patch.object(alerts, "backup_health", side_effect=AssertionError):
                    self.assertEqual(alerts.check_once(send=self.send), "disabled")
                self.assertEqual(watchdog.check_once(probe=Mock(side_effect=AssertionError),
                                                    send=self.send), "disabled")
        self.send.assert_not_called()
        self.assertFalse(list(self.root.iterdir()))

    def test_missing_store_alert_does_not_create_database(self):
        self.assertEqual(alerts.check_once(send=self.send), "delivered")
        self.send.assert_called_once_with(self.destination, alerts.MESSAGES["missing"])
        self.assertFalse(self.database.exists())
        self.assertEqual(alerts.check_once(send=self.send), "unchanged")

    def test_all_states_deduplicate_across_checks_and_restarts_then_recover(self):
        for state in ("missing", "stale", "verification-failed", "storage-copy-failed",
                      "unavailable", "healthy"):
            with self.subTest(state=state):
                self.assertEqual(self.notify(state), "delivered")
                self.assertEqual(self.notify(state), "unchanged")
                # A fresh module invocation shares only this persisted JSON.
                self.assertEqual(alerts.read_state(self.state, alerts.MESSAGES)["delivered"], state)
                self.send.assert_called_with(self.destination, alerts.MESSAGES[state])
        self.assertEqual(self.send.call_count, 6)
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.assertEqual(Path(str(self.state) + ".lock").stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.notify("missing"), "delivered")  # New incident after recovery.

    def test_initial_health_is_silent_and_unknown_state_is_sanitized(self):
        self.assertEqual(self.notify("healthy"), "initial-healthy")
        self.send.assert_not_called()
        self.assertEqual(self.notify("private-token/path/object/observation"), "delivered")
        self.send.assert_called_once_with(self.destination, alerts.MESSAGES["unavailable"])
        self.assertNotIn("private-token", self.state.read_text())

    def test_failed_delivery_does_not_deduplicate_and_retry_survives_restart(self):
        self.send.side_effect = RuntimeError(self.destination + " private observation")
        self.assertEqual(self.notify("stale", now=1000), "delivery-failed")
        self.assertIsNone(alerts.read_state(self.state, alerts.MESSAGES)["delivered"])
        self.assertEqual(self.notify("stale", now=1299), "retry-pending")
        self.assertEqual(self.notify("storage-copy-failed", now=1299), "retry-pending")
        self.send.side_effect = None
        self.assertEqual(self.notify("stale", now=1300), "delivered")
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(self.notify("healthy", now=1301), "delivered")

    def test_failed_recovery_is_retried(self):
        self.notify("missing", now=1000)
        self.send.side_effect = TimeoutError("private")
        self.assertEqual(self.notify("healthy", now=1001), "delivery-failed")
        self.assertEqual(self.notify("healthy", now=1002), "retry-pending")
        self.send.side_effect = None
        self.assertEqual(self.notify("healthy", now=1301), "delivered")

    def test_crash_after_acceptance_is_throttled_before_at_least_once_retry(self):
        # Simulate provider acceptance followed by a failed acknowledgment write.
        original = alerts.write_state
        writes = []
        def crash_on_ack(path, record):
            writes.append(record.copy())
            if len(writes) == 2:
                raise OSError("private filesystem detail")
            original(path, record)
        with patch.object(alerts, "write_state", side_effect=crash_on_ack):
            with self.assertRaises(OSError):
                self.notify("missing", now=1000)
        self.assertEqual(self.notify("missing", now=1001), "retry-pending")
        self.assertEqual(self.notify("missing", now=1300), "delivered")
        self.assertEqual(self.send.call_count, 2)

    def test_unwritable_state_cannot_send_an_untracked_message(self):
        with patch.object(alerts, "write_state", side_effect=PermissionError("private")):
            with self.assertRaises(PermissionError):
                self.notify("missing")
        self.send.assert_not_called()

    def test_invalid_destination_and_missing_secret_fail_before_evidence_read(self):
        for url in ("", "http://notify.invalid", "https://user:secret@notify.invalid"):
            with patch.dict(os.environ, {"ARB_BACKUP_ALERT_WEBHOOK_URL": url}):
                with patch.object(alerts, "backup_health", side_effect=AssertionError) as health:
                    with self.assertRaises(ValueError):
                        alerts.check_once(send=self.send)
                    health.assert_not_called()
        self.send.assert_not_called()

    def test_overlapping_check_cannot_send_twice(self):
        lock = Path(str(self.state) + ".lock")
        with lock.open("w") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.notify("missing"), "busy")
        self.send.assert_not_called()
        self.assertEqual(self.notify("missing"), "delivered")

    def test_bad_state_fails_closed_before_delivery(self):
        for content in ("[]", "private-token", '{"format":1}', '{"format":1,"delivered":"stale","retryAfter":NaN}'):
            self.state.write_text(content)
            with self.assertRaises((ValueError, AttributeError)):
                self.notify("missing")
        self.send.assert_not_called()

    def test_health_evidence_drives_alerts_and_verified_recovery_without_odds(self):
        init_db(self.database).close()
        cloud = {}
        def storage(action, name, local):
            if action == "upload":
                cloud[name] = Path(local).read_bytes()
            else:
                Path(local).write_bytes(cloud[name])
        self.assertEqual(alerts.check_once(send=self.send), "delivered")  # Missing
        with patch.object(remote, "backup", side_effect=RuntimeError("private")):
            with self.assertRaises(remote.BackupAttemptError):
                remote.run_once(self.database, storage)
        alerts.check_once(send=self.send)
        self.send.assert_called_with(self.destination, alerts.MESSAGES["verification-failed"])
        with self.assertRaises(remote.BackupAttemptError):
            remote.run_once(self.database, Mock(side_effect=RuntimeError("private")))
        alerts.check_once(send=self.send)
        self.send.assert_called_with(self.destination, alerts.MESSAGES["storage-copy-failed"])
        receipt = remote.run_once(self.database, storage)
        alerts.check_once(send=self.send)
        self.send.assert_called_with(self.destination, alerts.MESSAGES["healthy"])
        future = timestamp(receipt["verifiedAt"]) + 3600 + GRACE_SECONDS + 1
        health = backup_health(self.database, now=future)
        with patch.object(alerts, "backup_health", return_value=health):
            alerts.check_once(send=self.send)
        self.send.assert_called_with(self.destination, alerts.MESSAGES["stale"])
        self.assertEqual(self.send.call_count, 5)

    def test_webhook_only_sends_fixed_content_and_does_not_follow_redirects(self):
        response = Mock(status=204)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(alerts.urllib.request, "build_opener", return_value=opener):
            alerts.send_webhook(self.destination, alerts.MESSAGES["missing"])
        request = opener.open.call_args.args[0]
        self.assertEqual(json.loads(request.data), {
            "content": alerts.MESSAGES["missing"], "allowed_mentions": {"parse": []}})
        self.assertEqual(request.method, "POST")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 10)
        self.assertIsNone(alerts.NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.invalid"))
        for url in ("http://notify.invalid", "https://user:secret@notify.invalid", "", "https://notify.invalid/#secret"):
            with self.assertRaises(ValueError):
                alerts.https_url(url)

    def test_watchdog_runs_without_store_and_recovers_independently(self):
        probe = Mock(return_value=False)
        self.assertEqual(watchdog.check_once(probe=probe, send=self.send), "delivered")
        self.send.assert_called_once_with(self.destination, alerts.WATCHDOG_MESSAGES["unavailable"])
        self.assertEqual(watchdog.check_once(probe=probe, send=self.send), "unchanged")
        probe.return_value = True
        self.assertEqual(watchdog.check_once(probe=probe, send=self.send), "delivered")
        self.send.assert_called_with(self.destination, alerts.WATCHDOG_MESSAGES["healthy"])
        self.assertFalse(self.database.exists())

    def test_independent_heartbeat_is_sent_on_api_failure_and_recovery(self):
        probe = Mock(side_effect=[False, True])
        heartbeat = Mock()
        with patch.dict(os.environ, {"ARB_WATCHDOG_HEARTBEAT_ENABLED": "true"}):
            self.assertEqual(watchdog.check_once(probe=probe, send=self.send,
                                                 heartbeat=heartbeat), "delivered")
            self.assertEqual(watchdog.check_once(probe=probe, send=self.send,
                                                 heartbeat=heartbeat), "delivered")
        heartbeat.assert_has_calls([
            unittest.mock.call("https://deadman.invalid/check-in/private-token"),
            unittest.mock.call("https://deadman.invalid/check-in/private-token"),
        ])
        self.assertEqual(self.send.call_args_list, [
            unittest.mock.call(self.destination, alerts.WATCHDOG_MESSAGES["unavailable"]),
            unittest.mock.call(self.destination, alerts.WATCHDOG_MESSAGES["healthy"]),
        ])
        self.assertEqual(watchdog.DEADMAN_MONITOR_MESSAGES, {
            "missed": "Scanner watchdog warning: independent watchdog check-ins have stopped.",
            "recovered": "Scanner watchdog recovered: independent watchdog check-ins resumed.",
        })

    def test_heartbeat_request_is_fixed_and_does_not_forward_api_or_secret_data(self):
        response = Mock(status=204)
        response.read.return_value = b"private response"
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=None)
        opener = Mock()
        opener.open.return_value = response
        with patch.object(watchdog.urllib.request, "build_opener", return_value=opener):
            watchdog.send_heartbeat("https://deadman.invalid/check-in/private-token")
        request = opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://deadman.invalid/check-in/private-token")
        self.assertEqual(request.method, "GET")
        self.assertIsNone(request.data)
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 10)
        self.assertEqual(response.read.call_args.args, (1025,))
        self.assertIsNone(alerts.NoRedirect().redirect_request(
            None, None, 302, "", {}, "https://other.invalid"))

    def test_heartbeat_failure_logs_no_private_details_and_does_not_change_api_message(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"ARB_WATCHDOG_HEARTBEAT_ENABLED": "true"}):
            with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
                with self.assertRaises(KeyboardInterrupt):
                    alerts.run_loop(
                        lambda: watchdog.check_once(
                            probe=Mock(return_value=False), send=self.send,
                            heartbeat=Mock(side_effect=RuntimeError(
                                "private-token object-name observation"))),
                        sleep=Mock(side_effect=[None, KeyboardInterrupt]),
                    )
        self.assertNotIn("private-token", output.getvalue())
        self.assertNotIn("object-name", output.getvalue())
        self.assertNotIn("observation", output.getvalue())
        self.assertIn("check failed", output.getvalue())
        self.send.assert_called_once_with(
            self.destination, alerts.WATCHDOG_MESSAGES["unavailable"])

    def test_watchdog_only_probes_exact_public_liveness(self):
        for url in ("https://scanner.invalid/api/scanner/dashboard",
                    "https://scanner.invalid/api/healthz?token=private"):
            with patch.dict(os.environ, {"ARB_WATCHDOG_HEALTH_URL": url}):
                probe = Mock()
                with self.assertRaises(ValueError):
                    watchdog.check_once(probe=probe, send=self.send)
                probe.assert_not_called()
        for body, status, expected in (
                (b'{"status":"ok"}', 200, True), (b'{"status":"ok"}', 503, False),
                (b"<html>Login</html>", 200, False), (b"x" * 1025, 200, False)):
            response = Mock(status=status)
            response.read.return_value = body
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=None)
            opener = Mock()
            opener.open.return_value = response
            with patch.object(alerts.urllib.request, "build_opener", return_value=opener):
                self.assertEqual(watchdog.api_available("https://scanner.invalid/api/healthz"), expected)
        for error in (TimeoutError(self.destination), urllib.error.URLError("private")):
            opener.open.side_effect = error
            with patch.object(alerts.urllib.request, "build_opener", return_value=opener):
                self.assertFalse(watchdog.api_available("https://scanner.invalid/api/healthz"))

    def test_scheduled_check_keeps_running_and_logs_only_fixed_messages(self):
        check = Mock(side_effect=[RuntimeError(self.destination), "delivery-failed", "delivered"])
        output = io.StringIO()
        with contextlib.redirect_stderr(output), contextlib.redirect_stdout(output):
            with self.assertRaises(KeyboardInterrupt):
                alerts.run_loop(check, sleep=Mock(side_effect=[None, None, KeyboardInterrupt]))
        self.assertEqual(check.call_count, 3)
        self.assertNotIn(self.destination, output.getvalue())
        self.assertIn("retry", output.getvalue())


if __name__ == "__main__":
    unittest.main()
