import copy
import json
import os
import sqlite3
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from src.arb_alert_bot import init_db, run_once
from src.comparison_sheet import read_sheet
from src.sheet_columns import columns
from src.store import RECOVERY_WINDOW, SCHEMA_VERSION, recovery_hold
from src.store_backup import backup, inspect_backup, restore
from test_kalshi import fixture_event, FakeKalshi, NOW, SPORT


def make_sheet_fixture(path):
    event = fixture_event()
    prototype = copy.deepcopy(event["bookmakers"][0])
    for book, prices in (
        ("fanduel", (-140, 120)), ("betmgm", (-110, -110)), ("caesars", (-120, -105)),
    ):
        b = copy.deepcopy(prototype)
        b["key"] = book
        for out, price in zip(b["markets"][0]["outcomes"], prices):
            out["price"] = price
        event["bookmakers"].append(b)
    for book in event["bookmakers"]:
        book["markets"].append({
            "key": "spreads", "last_update": NOW.isoformat(),
            "outcomes": [{"name": event["home_team"], "point": -3, "price": -110},
                         {"name": event["away_team"], "point": 3, "price": -110}],
        })
    class Fake:
        last_quota = None
        def odds(self, sport, **kwargs):
            return [event]
    conn = init_db(path)
    try:
        with patch("src.arb_alert_bot.send_discord_alert", return_value=True):
            run_once(Fake(), conn, webhook_url="", sports=[SPORT], now=NOW, kalshi_client=FakeKalshi())
    finally:
        conn.close()
    return event


class ComparisonSheetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / "scanner.db")
        self.event = make_sheet_fixture(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def test_complete_matrix_and_non_arb_spreads_saved(self):
        data = read_sheet(db_path=self.path, now=NOW)
        self.assertEqual(len({c["key"] for c in columns()}), len(columns()))
        cash = next(r for r in data["rows"] if r["kind"] == "book_arb")
        for book in ("draftkings", "fanduel", "betmgm", "caesars"):
            for side in ("a", "b"):
                for field in ("american", "decimal", "implied"):
                    self.assertIsNotNone(cash["values"][f"{book}_{side}_{field}"])
        spreads = [r for r in data["rows"] if r["kind"] == "market" and "Spread" in r["values"]["market"]]
        self.assertTrue(spreads)
        self.assertIn("PUSH RISK", spreads[0]["values"]["settlement"])
        self.assertIsNone(spreads[0]["values"]["minNet"])

    def test_all_displayed_legs_add_up_and_minimum_is_exact(self):
        for row in read_sheet(db_path=self.path, now=NOW)["rows"]:
            if row["kind"] == "market":
                continue
            v = row["values"]
            dec = lambda key: Decimal(str(v[key]))
            self.assertEqual(dec("totalOutlay"), sum(dec(k) for k in
                ("leg_a_stake", "leg_b_stake", "contractCost", "fee")))
            self.assertEqual(dec("minNet"), min(dec("netA"), dec("netB")))
            self.assertAlmostEqual(v["roi"], v["minNet"] / v["totalOutlay"])

    def test_event_filter_and_distinct_legacy_identity(self):
        all_rows = read_sheet(db_path=self.path, now=NOW)["rows"]
        self.assertTrue(all_rows)
        self.assertEqual(read_sheet("unknown-event", self.path, NOW)["rows"], [])
        selected = read_sheet(self.event["id"], self.path, NOW)
        self.assertTrue(all(r["eventId"] == self.event["id"] for r in selected["rows"]))
        self.assertTrue(selected["alertHistory"])
        self.assertTrue(selected["scans"])  # Always the explicitly labeled account-wide audit.

    def test_legacy_quotes_are_unknown_not_fabricated(self):
        conn = sqlite3.connect(self.path)
        row = conn.execute("SELECT id,payload FROM observations LIMIT 1").fetchone()
        payload = json.loads(row[1])
        payload.pop("event_id")
        payload.pop("source_captured_at")
        conn.execute("UPDATE observations SET payload=? WHERE id=?", (json.dumps(payload), row[0]))
        conn.commit()
        conn.close()
        row = next(r for r in read_sheet(db_path=self.path, now=NOW)["rows"] if r["eventId"].startswith("legacy:"))
        self.assertIsNone(row["values"]["betmgm_a_american"])
        self.assertIn("unavailable", row["values"]["settlement"])

    def test_snapshot_read_is_consistent_readonly_and_no_network(self):
        before = Path(self.path).read_bytes()
        with patch("urllib.request.urlopen", side_effect=AssertionError("No provider requests")):
            data = read_sheet(db_path=self.path, now=NOW + timedelta(minutes=10))
        self.assertTrue(all(r["freshness"] == "STALE" for r in data["rows"]))
        self.assertTrue(all("HISTORICAL" in r["values"]["badges"] for r in data["rows"]))
        self.assertEqual(Path(self.path).read_bytes(), before)
        missing = str(Path(self.temp.name) / "missing.db")
        self.assertEqual(read_sheet(db_path=missing)["rows"], [])
        self.assertFalse(os.path.exists(missing))

    def test_fee_review_warning_is_visible_in_sheet_and_export_evidence(self):
        review_day = datetime(2027, 3, 3, tzinfo=timezone.utc)
        data = read_sheet(db_path=self.path, now=review_day)
        self.assertIn("Research warning:", data["notes"])
        self.assertIn("Official Fee Specification Review", {column["label"] for column in data["columns"]})
        row = next(r for r in data["rows"] if r["kind"] == "kalshi")
        self.assertIn("review by 2027-03-03", row["values"]["feeSpecWarning"])
        self.assertIn("Research warning:", row["values"]["feeEvidence"])
        self.assertIn("review_due", row["comparison"]["sizing"]["feeSpecStatus"])

    def test_schema_four_backup_restores_with_sheet_migration_and_spend_hold(self):
        conn = sqlite3.connect(self.path)
        conn.execute("DROP TABLE event_snapshots")
        conn.execute("UPDATE schema_meta SET value='4' WHERE key='schema_version'")
        conn.commit()
        conn.close()
        snapshot = Path(self.temp.name) / "old-schema.sqlite3"
        backup(self.path, snapshot)
        self.assertTrue(inspect_backup(snapshot)["tables"])
        target = Path(self.temp.name) / "restored.db"
        before = time.time()
        restore(target, snapshot, offline=True, accept_snapshot_history=True)
        conn = init_db(str(target), allow_create=False)
        try:
            self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(SCHEMA_VERSION))
            self.assertGreaterEqual(recovery_hold(conn), before + RECOVERY_WINDOW)
            self.assertTrue(conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM event_snapshots").fetchone()[0], 0)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
