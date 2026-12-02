import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.error import HTTPError

from src.arb_alert_bot import (
    SCHEMA_VERSION,
    american_to_decimal,
    best_cross_book_pair,
    build_discord_payload,
    classify_quote_freshness,
    extract_arbs_from_event,
    fingerprint_arb,
    init_db,
    record_alert,
    run_once,
    send_discord_alert,
    should_send_alert,
)


class FakeClient:
    def __init__(self, events, last_quota=None):
        self._events = events
        self.last_quota = last_quota

    def odds(self, sport, *, regions, markets, bookmakers, odds_format):
        kwargs = {
            "regions": regions,
            "markets": markets,
            "bookmakers": bookmakers,
            "odds_format": odds_format,
        }
        self.last_request = (sport, kwargs)
        return self._events


def synthetic_event(now):
    updated = (now - timedelta(seconds=30)).isoformat()
    return {
        "id": "evt_101",
        "home_team": "New York Knicks",
        "away_team": "Boston Celtics",
        "commence_time": (now + timedelta(hours=3)).isoformat(),
        "bookmakers": [
            {
                "key": "draftkings",
                "markets": [
                    {
                        "key": "h2h",
                        "last_update": updated,
                        "outcomes": [
                            {"name": "Boston Celtics", "price": 130},
                            {"name": "New York Knicks", "price": 130},
                        ],
                    }
                ],
            },
            {
                "key": "fanduel",
                "markets": [
                    {
                        "key": "h2h",
                        "last_update": updated,
                        "outcomes": [
                            {"name": "Boston Celtics", "price": 120},
                            {"name": "New York Knicks", "price": 105},
                        ],
                    }
                ],
            },
            {
                "key": "betmgm",
                "markets": [
                    {
                        "key": "h2h",
                        "last_update": updated,
                        "outcomes": [
                            {"name": "Boston Celtics", "price": 110},
                            {"name": "New York Knicks", "price": 100},
                        ],
                    }
                ],
            },
        ],
    }


class TestArbScannerV31(unittest.TestCase):
    def test_american_odds_conversion_and_validation(self):
        self.assertAlmostEqual(american_to_decimal(-100), 2.0)
        self.assertAlmostEqual(american_to_decimal(150), 2.5)
        for invalid in (0, True, float("nan"), float("inf")):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    american_to_decimal(invalid)

    def test_freshness_classification_and_future_skew(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        market = {"key": "h2h"}
        event = {"id": "e1"}
        self.assertEqual(
            classify_quote_freshness(market, {"price": 120}, event, now=now),
            "unknown",
        )
        self.assertEqual(
            classify_quote_freshness(
                market,
                {"last_update": (now - timedelta(seconds=90)).isoformat()},
                event,
                now=now,
            ),
            "fresh",
        )
        self.assertEqual(
            classify_quote_freshness(
                market,
                {"last_update": (now - timedelta(seconds=600)).isoformat()},
                event,
                now=now,
            ),
            "stale",
        )
        self.assertEqual(
            classify_quote_freshness(
                market,
                {"last_update": (now + timedelta(minutes=10)).isoformat()},
                event,
                now=now,
            ),
            "unknown",
        )
        self.assertEqual(
            classify_quote_freshness(
                market, {"last_update": "not-a-date"}, event, now=now
            ),
            "unknown",
        )

    def test_multi_book_optimizer_calculates_rounded_actual_payouts(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        opportunities = extract_arbs_from_event(
            "basketball_nba",
            synthetic_event(now),
            books=["draftkings", "fanduel", "betmgm"],
            now=now,
        )
        self.assertEqual(len(opportunities), 1)
        label, fingerprint, arb = opportunities[0]
        self.assertEqual(label, "Moneyline (H2H)")
        self.assertEqual(
            fingerprint,
            fingerprint_arb("basketball_nba", "evt_101", "h2h", "moneyline", arb),
        )
        self.assertEqual({arb["book_a"], arb["book_b"]}, {"draftkings", "fanduel"})
        self.assertEqual(arb["price_a"], 130)
        self.assertEqual(arb["price_b"], 120)
        self.assertEqual(arb["stake_a"], 49.0)
        self.assertEqual(arb["stake_b"], 51.0)
        self.assertEqual(arb["target_stake"], 100.0)
        self.assertEqual(arb["total_rounded_stake"], 100.0)
        self.assertAlmostEqual(arb["net_if_a_wins"], 12.70, places=2)
        self.assertAlmostEqual(arb["net_if_b_wins"], 12.20, places=2)
        self.assertAlmostEqual(arb["real_profit"], 12.20, places=2)
        self.assertEqual(arb["freshness"], "fresh")

    def test_optimizer_rejects_same_book_and_stale_quotes(self):
        side_a = [
            {"book": "BookA", "side": "A", "price": 130, "freshness": "fresh"},
            {"book": "BookB", "side": "A", "price": 130, "freshness": "stale"},
        ]
        side_b = [
            {"book": "booka", "side": "B", "price": 130, "freshness": "fresh"}
        ]
        self.assertIsNone(best_cross_book_pair(side_a, side_b))

    def test_canonical_fingerprint_ignores_leg_order(self):
        first = {
            "book_a": "DraftKings",
            "side_a": "Home",
            "point_a": -3.5,
            "price_a": -105,
            "book_b": "FanDuel",
            "side_b": "Away",
            "point_b": 3.5,
            "price_b": -105,
        }
        reversed_legs = {
            "book_a": "FANDUEL",
            "side_a": "Away",
            "point_a": 3.5,
            "price_a": -105,
            "book_b": "draftkings",
            "side_b": "Home",
            "point_b": -3.5,
            "price_b": -105,
        }
        self.assertEqual(
            fingerprint_arb("basketball_nba", "event", "spreads", "line", first),
            fingerprint_arb(
                "basketball_nba", "event", "spreads", "line", reversed_legs
            ),
        )

    def test_fingerprint_tracks_opportunity_and_dedup_respects_roi_improvement(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        _, fingerprint, arb = extract_arbs_from_event(
            "basketball_nba", synthetic_event(now), now=now
        )[0]
        changed_prices = dict(arb, price_a=135, price_b=125)
        self.assertEqual(
            fingerprint,
            fingerprint_arb(
                "basketball_nba",
                "evt_101",
                "h2h",
                "moneyline",
                changed_prices,
            ),
        )

        conn = init_db(":memory:")
        try:
            record_alert(
                conn,
                fingerprint,
                "basketball_nba",
                "Boston Celtics @ New York Knicks",
                "Moneyline (H2H)",
                arb,
                now=now,
            )
            self.assertFalse(
                should_send_alert(
                    conn, fingerprint, arb["roi_pct"] + 0.49, now=now + timedelta(minutes=5)
                )
            )
            self.assertTrue(
                should_send_alert(
                    conn, fingerprint, arb["roi_pct"] + 0.50, now=now + timedelta(minutes=5)
                )
            )
            updated_arb = dict(
                arb,
                price_a=135,
                price_b=125,
                roi_pct=arb["roi_pct"] + 0.50,
                real_profit=arb["real_profit"] + 0.50,
            )
            record_alert(
                conn,
                fingerprint,
                "basketball_nba",
                "Boston Celtics @ New York Knicks",
                "Moneyline (H2H)",
                updated_arb,
                now=now + timedelta(minutes=5),
            )
            stored = conn.execute(
                "SELECT price_a, price_b, alert_count FROM seen_arbs "
                "WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchone()
            self.assertEqual(stored, (135, 125, 2))
            self.assertTrue(
                should_send_alert(
                    conn, fingerprint, arb["roi_pct"], now=now + timedelta(minutes=126)
                )
            )
        finally:
            conn.close()

    def test_future_and_started_events_are_not_scanned(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        event = synthetic_event(now)
        event["commence_time"] = (now - timedelta(minutes=1)).isoformat()
        self.assertEqual(
            extract_arbs_from_event("basketball_nba", event, now=now), []
        )
        event.pop("commence_time")
        self.assertEqual(
            extract_arbs_from_event("basketball_nba", event, now=now), []
        )

    def test_different_spread_lines_are_never_matched(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        updated = (now - timedelta(seconds=30)).isoformat()
        event = synthetic_event(now)
        event["bookmakers"] = [
            {
                "key": "draftkings",
                "markets": [
                    {
                        "key": "spreads",
                        "last_update": updated,
                        "outcomes": [
                            {"name": "New York Knicks", "point": -3.5, "price": 130},
                            {"name": "Boston Celtics", "point": 3.5, "price": 130},
                        ],
                    }
                ],
            },
            {
                "key": "fanduel",
                "markets": [
                    {
                        "key": "spreads",
                        "last_update": updated,
                        "outcomes": [
                            {"name": "New York Knicks", "point": -4.5, "price": 120},
                            {"name": "Boston Celtics", "point": 4.5, "price": 120},
                        ],
                    }
                ],
            },
        ]
        self.assertEqual(
            extract_arbs_from_event(
                "basketball_nba",
                event,
                books=["draftkings", "fanduel"],
                now=now,
            ),
            [],
        )

    def test_stale_event_quotes_are_rejected(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        event = synthetic_event(now)
        for bookmaker in event["bookmakers"]:
            for market in bookmaker["markets"]:
                market["last_update"] = (now - timedelta(seconds=601)).isoformat()
        self.assertEqual(
            extract_arbs_from_event(
                "basketball_nba",
                event,
                books=["draftkings", "fanduel", "betmgm"],
                now=now,
            ),
            [],
        )

    def test_failed_discord_delivery_does_not_record_alert(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        client = FakeClient([synthetic_event(now)])
        with tempfile.TemporaryDirectory() as directory:
            conn = init_db(os.path.join(directory, "failed-alert.db"))
            try:
                with patch(
                    "src.arb_alert_bot.send_discord_alert", return_value=False
                ) as send_alert:
                    result = run_once(
                        client,
                        conn,
                        webhook_url="https://example.invalid/webhook",
                        sports=["basketball_nba"],
                        books=["draftkings", "fanduel", "betmgm"],
                        now=now,
                    )
                self.assertEqual(send_alert.call_count, 1)
                self.assertEqual(result[0]["status"], "partial")
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM seen_arbs").fetchone()[0], 0
                )
                run = conn.execute(
                    "SELECT status, new_alerts_sent, error_message FROM scan_runs"
                ).fetchone()
                self.assertEqual(run[:2], ("partial", 0))
                self.assertIn("could not be delivered", run[2])
            finally:
                conn.close()

    def test_alert_deduplication_and_scan_quota_logging(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        event = synthetic_event(now)
        client = FakeClient(
            [event],
            last_quota={"credits_used": 2, "credits_remaining": 98},
        )
        with tempfile.TemporaryDirectory() as directory:
            conn = init_db(os.path.join(directory, "test.db"))
            try:
                with patch(
                    "src.arb_alert_bot.send_discord_alert", return_value=True
                ) as send_alert:
                    first = run_once(
                        client,
                        conn,
                        webhook_url="https://example.invalid/webhook",
                        sports=["basketball_nba"],
                        books=["draftkings", "fanduel", "betmgm"],
                        now=now,
                    )
                    second = run_once(
                        client,
                        conn,
                        webhook_url="https://example.invalid/webhook",
                        sports=["basketball_nba"],
                        books=["draftkings", "fanduel", "betmgm"],
                        now=now + timedelta(minutes=5),
                    )
                self.assertEqual(send_alert.call_count, 1)
                self.assertEqual(first[0]["new_alerts_sent"], 1)
                self.assertEqual(second[0]["new_alerts_sent"], 0)
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM seen_arbs").fetchone()[0], 1
                )
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM scan_runs").fetchone()[0], 2
                )
                latest = conn.execute(
                    "SELECT status, credits_used, credits_remaining FROM scan_runs "
                    "ORDER BY id DESC LIMIT 1"
                ).fetchone()
                self.assertEqual(latest, ("ok", 2, 98))
                self.assertNotIn("include_live", client.last_request[1])
            finally:
                conn.close()

    def test_api_errors_are_logged_with_quota_metrics(self):
        class FailingClient:
            last_quota = {"requests_used": 3, "requests_remaining": 9}

            def odds(self, sport, **kwargs):
                raise RuntimeError("temporary API failure")

        with tempfile.TemporaryDirectory() as directory:
            conn = init_db(os.path.join(directory, "errors.db"))
            try:
                result = run_once(
                    FailingClient(),
                    conn,
                    sports=["basketball_nba"],
                    now=datetime(2026, 12, 2, 21, tzinfo=timezone.utc),
                )
                self.assertEqual(result[0]["status"], "error")
                row = conn.execute(
                    "SELECT status, credits_used, credits_remaining, error_message "
                    "FROM scan_runs"
                ).fetchone()
                self.assertEqual(row[:3], ("error", 3, 9))
                self.assertIn("temporary API failure", row[3])
            finally:
                conn.close()

    def test_additive_schema_migration_and_future_version_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = os.path.join(directory, "legacy.db")
            legacy = sqlite3.connect(db_path)
            legacy.execute(
                "CREATE TABLE scan_runs (id INTEGER PRIMARY KEY, ran_at TEXT, sport TEXT)"
            )
            legacy.commit()
            legacy.close()

            conn = init_db(db_path)
            try:
                columns = {
                    row[1] for row in conn.execute("PRAGMA table_info(scan_runs)")
                }
                self.assertTrue(
                    {
                        "status",
                        "events_found",
                        "arbs_detected",
                        "new_alerts_sent",
                        "credits_used",
                        "credits_remaining",
                        "error_message",
                    }.issubset(columns)
                )
                self.assertEqual(
                    conn.execute(
                        "SELECT value FROM schema_meta WHERE key='schema_version'"
                    ).fetchone()[0],
                    str(SCHEMA_VERSION),
                )
            finally:
                conn.close()

            future_db = os.path.join(directory, "future.db")
            future = sqlite3.connect(future_db)
            future.execute(
                "CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            future.execute(
                "INSERT INTO schema_meta (key, value) VALUES ('schema_version', '99')"
            )
            future.commit()
            future.close()
            with self.assertRaisesRegex(RuntimeError, "newer"):
                init_db(future_db)

    def test_pid_lock_blocks_second_owner_and_releases_only_its_own_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            lock_path = os.path.join(directory, "scanner.lock")
            from src.arb_alert_bot import acquire_lock, release_lock

            acquire_lock(lock_path)
            with self.assertRaises(RuntimeError):
                acquire_lock(lock_path)
            release_lock(lock_path)
            self.assertFalse(os.path.exists(lock_path))

    def test_discord_429_retry_is_bounded_and_payload_is_cautious(self):
        now = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
        arb = extract_arbs_from_event(
            "basketball_nba",
            synthetic_event(now),
            books=["draftkings", "fanduel", "betmgm"],
            now=now,
        )[0][2]
        payload = build_discord_payload(
            "basketball_nba",
            "Boston Celtics @ New York Knicks",
            "2026-12-03T00:00:00Z",
            "Moneyline (H2H)",
            arb,
        )
        self.assertEqual(payload["allowed_mentions"], {"parse": []})
        description = payload["embeds"][0]["description"]
        self.assertIn("Observation only", description)
        self.assertIn("current odds, limits", description)
        self.assertIn("settlement rules", description)
        self.assertIn("Target total stake: **$100.00**", payload["embeds"][0]["fields"][2]["value"])
        self.assertIn("Actual total outlay: **$100.00**", payload["embeds"][0]["fields"][2]["value"])

        unverified_payload = build_discord_payload(
            "basketball_nba",
            "Boston Celtics @ New York Knicks",
            "2026-12-03T00:00:00Z",
            "Moneyline (H2H)",
            dict(arb, freshness="unknown"),
        )
        self.assertIn("Unverified", unverified_payload["embeds"][0]["title"])
        self.assertEqual(unverified_payload["embeds"][0]["color"], 16753920)
        self.assertIn("INFORMATIONAL", unverified_payload["embeds"][0]["description"])

        response = type(
            "Response",
            (),
            {
                "status": 204,
                "__enter__": lambda self: self,
                "__exit__": lambda self, *args: False,
            },
        )()
        http_error = HTTPError(
            "https://example.invalid/webhook",
            429,
            "Too Many Requests",
            {"Retry-After": "999"},
            None,
        )
        calls = []

        def fake_urlopen(request, timeout):
            calls.append((request, timeout))
            if len(calls) == 1:
                raise http_error
            return response

        sleeps = []
        self.assertTrue(
            send_discord_alert(
                "https://example.invalid/webhook",
                "basketball_nba",
                "Boston Celtics @ New York Knicks",
                "2026-12-03T00:00:00Z",
                "Moneyline (H2H)",
                arb,
                sleep_fn=sleeps.append,
                urlopen_fn=fake_urlopen,
            )
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [30.0])


if __name__ == "__main__":
    unittest.main()
