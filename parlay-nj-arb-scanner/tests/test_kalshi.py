import io
import json
import os
import sqlite3
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import MagicMock, patch

from src.arb_alert_bot import init_db, run_once, SCHEMA_VERSION
from src.cross_platform_data import calculate_saved, quote_status, read_cross_platform
from src.dashboard_data import read_dashboard
from src.hedging import hedge_existing, optimize_new_pair
from src.kalshi import KalshiClient, buy_offer
from src.kalshi_matching import game_key, match_market
from src.kalshi_scan import scan_sport

NOW = datetime(2026, 12, 2, 21, tzinfo=timezone.utc)
SPORT = "basketball_nba"


def fixture_event():
    return {
        "id": "fixture-not-live", "home_team": "New York Knicks",
        "away_team": "Boston Celtics", "commence_time": "2026-12-03T00:30:00Z",
        "bookmakers": [{
            "key": "draftkings",
            "markets": [{"key": "h2h", "last_update": (NOW - timedelta(seconds=20)).isoformat(),
                         "outcomes": [{"name": "New York Knicks", "price": 130},
                                      {"name": "Boston Celtics", "price": -140}]}],
        }],
    }


def fixture_market():
    return {
        "ticker": "KXNBAGAME-26DEC02BOSNYK-NYK",
        "event_ticker": "KXNBAGAME-26DEC02BOSNYK",
        "status": "active", "market_type": "binary", "notional_value_dollars": "1.0000",
        "result": "", "title": "New York wins", "yes_sub_title": "New York",
        "rules_primary": "If New York wins the Boston vs New York Pro Basketball game originally scheduled for Dec 2, 2026, then the market resolves to Yes.",
        "rules_secondary": "Postponed games have a 48-hour window. Otherwise markets resolve to a fair price.",
    }


class FakeKalshi:
    def __init__(self):
        self.calls = 0

    def series(self, sport):
        return {"fee_type": "quadratic_with_maker_fees", "fee_multiplier": 1}

    def markets(self, sport):
        return [fixture_market()], False

    def orderbook(self, ticker):
        self.calls += 1
        return {"orderbook_fp": {"yes_dollars": [["0.65", "500.50"]],
                                 "no_dollars": [["0.20", "500.00"]]}}, NOW


class TestKalshiMath(unittest.TestCase):
    def test_asks_are_complement_of_opposite_bid_not_last_trade(self):
        payload = {"orderbook_fp": {"yes_dollars": [["0.40", "12.9"], ["0.65", "25.5"]],
                                    "no_dollars": [["0.30", "10.2"]]}}
        self.assertEqual(buy_offer(payload, "no"), {"ask": Decimal(".35"), "available": 25})
        self.assertEqual(buy_offer(payload, "yes"), {"ask": Decimal(".70"), "available": 10})
        self.assertIsNone(buy_offer({"orderbook_fp": {}}, "yes"))

    def test_fixed_stake_contracts_fees_and_actual_both_outcomes(self):
        result = hedge_existing(100, 130, ".35", 500, 1)
        self.assertEqual(result["contracts"], 230)
        self.assertEqual(result["contractCost"], 80.50)
        self.assertEqual(result["feeEstimate"], 3.67)
        self.assertEqual(result["totalOutlay"], 184.17)
        self.assertEqual(result["minProfit"], 45.83)
        self.assertEqual(result["netIfSportsbookWins"], result["netIfKalshiWins"])
        self.assertTrue(result["improvesWorstCase"])

    def test_depth_caps_sizing_instead_of_faking_a_full_fill(self):
        result = hedge_existing(100, 130, ".35", 20, 1)
        self.assertEqual(result["contracts"], 20)
        self.assertTrue(result["liquidityLimited"])
        self.assertLess(result["minProfit"], 0)
        self.assertGreater(result["minProfit"], -100)

    def test_losing_hedge_not_arbitrage_and_multiplier_applied(self):
        ordinary = hedge_existing(100, 100, ".60", 500, 1)
        double = hedge_existing(100, 100, ".60", 500, 2)
        self.assertLess(ordinary["minProfit"], 0)
        self.assertTrue(ordinary["improvesWorstCase"])
        self.assertLess(double["minProfit"], ordinary["minProfit"])

    def test_new_pair_rounding_respects_budget_and_both_payouts(self):
        result = optimize_new_pair(100, 130, ".35", 500, 1, 1)
        self.assertLessEqual(result["totalOutlay"], 100)
        self.assertGreater(result["minProfit"], 0)
        self.assertEqual(result["sportsbookStake"] % 1, 0)
        self.assertEqual(result["minProfit"], min(result["netIfSportsbookWins"], result["netIfKalshiWins"]))

    def test_malformed_math_inputs_rejected(self):
        for stake in (True, float("nan"), -1, 0, ".001", 100001):
            with self.subTest(stake=stake), self.assertRaises(ValueError):
                hedge_existing(stake, 130, ".35", 100, 1)
        for ask, depth, mult in (("NaN", 100, 1), (0, 100, 1), (1, 100, 1), (".5", 0, 1), (".5", 1.5, 1), (".5", 1, None)):
            with self.assertRaises(ValueError):
                hedge_existing(100, 130, ask, depth, mult)

    def test_fee_can_remove_apparent_profit(self):
        result = hedge_existing(100, 100, ".495", 500, 1)
        self.assertLess(result["minProfit"], 0)

    def test_orderbook_bad_values_never_create_liquidity(self):
        payload = {"orderbook_fp": {"yes_dollars": [["NaN", "100"], ["1", 10], ["0.7", ".5"], [True, 10]]}}
        self.assertIsNone(buy_offer(payload, "no"))


class TestKalshiMatching(unittest.TestCase):
    def test_matches_exact_teams_game_and_eastern_date(self):
        self.assertEqual(game_key(SPORT, fixture_event()), "26DEC02BOSNYK")
        self.assertEqual(match_market(SPORT, fixture_event(), fixture_market()), "New York Knicks")

    def test_wrong_date_futures_regulation_and_unknown_teams_rejected(self):
        for key, value in (("event_ticker", "KXNBAGAME-26DEC03BOSNYK"),
                           ("market_type", "scalar"), ("status", "closed"),
                           ("notional_value_dollars", "100"),
                           ("rules_primary", "If New York wins in regulation then Yes."),
                           ("rules_secondary", ""), ("mve_collection_ticker", "COMBO")):
            market = fixture_market()
            market[key] = value
            self.assertIsNone(match_market(SPORT, fixture_event(), market))
        event = fixture_event()
        event["home_team"] = "Unknown York"
        self.assertIsNone(match_market(SPORT, event, fixture_market()))

    def test_nhl_allowlist_uses_exchange_codes(self):
        event = fixture_event()
        event.update(home_team="San Jose Sharks", away_team="New Jersey Devils")
        self.assertEqual(game_key("icehockey_nhl", event), "26DEC02NJSJ")


class TestKalshiPersistence(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "test.db")
        self.conn = init_db(self.path)
        self.conn.row_factory = sqlite3.Row
        self.client = FakeKalshi()

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def scan(self, events=None):
        scan_sport(self.client, self.conn, SPORT, events or [fixture_event()], now=NOW)

    def test_saved_comparisons_deduplicate_and_show_original_snapshot_age(self):
        self.scan()
        self.scan()
        saved = read_dashboard(self.path, NOW)
        self.assertEqual(len(saved["comparisons"]), 2)
        self.assertEqual(saved["kalshi"]["status"], "ok")
        positive = next(c for c in saved["comparisons"] if c["sportsbookTeam"] == "New York Knicks")
        self.assertEqual(positive["classification"], "potential_arbitrage")
        self.assertEqual(positive["contractSide"], "no")
        self.assertEqual(positive["quoteStatus"], "snapshot")
        self.assertEqual(positive["settlementStatus"], "review_required")
        self.assertEqual(quote_status(positive, NOW + timedelta(seconds=31)), "stale")
        stale = read_dashboard(self.path, NOW + timedelta(seconds=31))
        self.assertTrue(all(c["quoteStatus"] == "stale" for c in stale["comparisons"]))
        calculated = calculate_saved(positive["id"], 100, self.path, NOW)
        self.assertEqual(calculated["sizing"]["contracts"], 230)
        self.assertEqual(calculated["quoteStatus"], "snapshot")
        actual_odds = calculate_saved(positive["id"], 100, self.path, NOW, sportsbook_odds=100)
        self.assertEqual(actual_odds["americanOdds"], 100)
        self.assertEqual(actual_odds["sizing"]["contracts"], 200)

    def test_unknown_sportsbook_timestamp_is_never_called_fresh(self):
        event = fixture_event()
        del event["bookmakers"][0]["markets"][0]["last_update"]
        self.scan([event])
        saved = read_dashboard(self.path, NOW)
        self.assertTrue(all(c["quoteStatus"] == "unknown" for c in saved["comparisons"]))

    def test_stale_quotes_and_ambiguous_games_are_not_compared(self):
        event = fixture_event()
        event["bookmakers"][0]["markets"][0]["last_update"] = (NOW - timedelta(seconds=301)).isoformat()
        self.scan([event])
        self.scan([fixture_event(), fixture_event()])
        self.assertEqual(self.client.calls, 0)
        self.assertEqual(read_cross_platform(self.conn)["comparisons"], [])

    def test_bad_fee_type_is_logged_not_assumed_free(self):
        self.client.series = lambda sport: {"fee_type": "unknown", "fee_multiplier": 1}
        self.scan()
        self.assertEqual(read_cross_platform(self.conn)["kalshi"]["status"], "error")
        self.assertEqual(self.client.calls, 0)

    def test_network_failure_does_not_break_sportsbook_scan_history(self):
        self.client.series = MagicMock(side_effect=RuntimeError("Public data unavailable"))
        parlay = MagicMock()
        parlay.odds.return_value = [fixture_event()]
        parlay.last_quota = None
        run_once(parlay, self.conn, webhook_url="", sports=[SPORT], now=NOW, kalshi_client=self.client)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM scan_runs").fetchone()[0], 1)
        self.assertEqual(self.conn.execute("SELECT status FROM kalshi_scan_runs").fetchone()[0], "error")

    def test_old_schema_can_be_read_and_migrates_without_losing_history(self):
        self.conn.execute("INSERT INTO scan_runs(ran_at,sport) VALUES(?,?)", (NOW.isoformat(), SPORT))
        self.conn.execute("DROP TABLE hedge_comparisons")
        self.conn.execute("DROP TABLE kalshi_scan_runs")
        self.conn.execute("UPDATE schema_meta SET value='2' WHERE key='schema_version'")
        self.conn.commit()
        self.assertEqual(read_dashboard(self.path, NOW)["comparisons"], [])
        migrated = init_db(self.path)
        try:
            self.assertEqual(migrated.execute("SELECT COUNT(*) FROM scan_runs").fetchone()[0], 1)
            self.assertEqual(migrated.execute("SELECT value FROM schema_meta").fetchone()[0], str(SCHEMA_VERSION))
        finally:
            migrated.close()

    def test_read_calculator_does_not_use_providers_or_create_missing_db(self):
        missing = os.path.join(self.temp.name, "missing.db")
        with self.assertRaises(ValueError):
            calculate_saved(1, 100, missing, NOW)
        self.assertFalse(os.path.exists(missing))
        self.scan()
        cid = self.conn.execute("SELECT id FROM hedge_comparisons LIMIT 1").fetchone()[0]
        with patch("urllib.request.urlopen", side_effect=AssertionError("No network")):
            self.assertIn("sizing", calculate_saved(cid, 100, self.path, NOW))
            self.assertTrue(read_dashboard(self.path, NOW)["comparisons"])


class TestKalshiClient(unittest.TestCase):
    def test_429_has_one_bounded_retry_and_get_only(self):
        def limited(req, timeout):
            self.assertEqual(req.method, "GET")
            self.assertIsNone(req.data)
            self.assertNotIn("Authorization", req.headers)
            raise urllib.error.HTTPError(req.full_url, 429, "limit", {"Retry-After": "999"}, io.BytesIO())
        opener = MagicMock(side_effect=limited)
        sleep = MagicMock()
        client = KalshiClient(opener=opener, sleep_fn=sleep)
        with self.assertRaises(RuntimeError):
            client.series(SPORT)
        self.assertEqual(opener.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_pagination_has_hard_bound(self):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps({"markets": [], "cursor": "next"}).encode()
        opener = MagicMock(return_value=response)
        markets, truncated = KalshiClient(opener=opener).markets(SPORT)
        self.assertEqual(markets, [])
        self.assertTrue(truncated)
        self.assertEqual(opener.call_count, 2)


if __name__ == "__main__":
    unittest.main()
