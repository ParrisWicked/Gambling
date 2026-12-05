"""All fixtures are offline. No credentials, provider requests or trading."""
import copy
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from src.arb_alert_bot import init_db
from src.comparison_sheet import read_sheet
from src.cross_platform_data import read_cross_platform, calculate_saved, quote_status, MAX_COMPARISON_BYTES
from src.kalshi import buy_ladder, KalshiClient, BOOK_DEPTH, strict_time
from src.kalshi_scan import scan_sport
from src.ladder_math import consume, hedge_ladder, optimize_ladder, size_ladder
from src.fee_spec_review import (
    compare_fee_documentation, fee_spec_status, record_fee_documentation_check,
)
from src.settlement_review import FIELDS, list_review_history, save_review, evidence_version
from src.store_backup import backup, restore
from test_kalshi import NOW, SPORT, FakeKalshi, fixture_event


def book(raw=None):
    return buy_ladder({"orderbook_fp": {"yes_dollars": raw or [
        [".40", "100.00"], [".80", "10.90"], [".60", "20.99"]]}}, "no")


class FeeSpecProvenanceTests(unittest.TestCase):
    FIXTURES = Path(__file__).parent / "fixtures"

    def document(self, name):
        return json.loads((self.FIXTURES / name).read_text(encoding="utf-8"))

    def test_verified_spec_age_is_dated_and_warns_at_review_deadline(self):
        recent = fee_spec_status(NOW)
        self.assertEqual(recent["feeSpecVersion"], "kalshi-official-fees-verified-2026-12-03")
        self.assertEqual(recent["feeSpecCheckedAt"], "2026-12-03")
        self.assertEqual(recent["feeSpecReviewDueAt"], "2027-03-03")
        self.assertEqual(recent["feeSpecStatus"], "current")
        self.assertEqual(recent["feeSpecWarning"], "")
        due = fee_spec_status(datetime(2027, 3, 3, tzinfo=timezone.utc))
        self.assertEqual(due["feeSpecStatus"], "review_due")
        self.assertIn("last verified 2026-12-03", due["feeSpecWarning"])
        self.assertIn("due for review by 2027-03-03", due["feeSpecWarning"])

    def test_only_explicit_approved_check_records_changed_rules(self):
        with tempfile.TemporaryDirectory() as temp:
            state_path = Path(temp) / "fee-spec-state.json"
            changed = self.document("kalshi_fee_spec_changed.json")
            unapproved = compare_fee_documentation(changed)
            self.assertEqual(unapproved["status"], "approval_required")
            self.assertFalse(state_path.exists())
            with self.assertRaises(PermissionError):
                record_fee_documentation_check(changed, state_path=state_path)
            self.assertFalse(state_path.exists())

            result = record_fee_documentation_check(
                changed, approved=True, checked_at="2026-12-05", state_path=state_path,
            )
            self.assertTrue(result["changed"])
            self.assertEqual(result["status"], "changed")
            self.assertIn("existing fee model remains unchanged", result["warning"])
            status = fee_spec_status(NOW, state_path=state_path)
            self.assertEqual(status["feeSpecStatus"], "changed")
            self.assertIn("existing fee model is unchanged", status["feeSpecWarning"])

    def test_matching_stored_doc_fixture_keeps_baseline_and_model_version(self):
        baseline = self.document("kalshi_fee_spec_verified.json")
        result = compare_fee_documentation(baseline, approved=True)
        self.assertFalse(result["changed"])
        self.assertEqual(result["status"], "current")
        sized = size_ladder(100, 130, book(), 35, 1)
        self.assertEqual(sized["feeVersion"], "kalshi-quadratic-taker-2026-12-03")
        self.assertEqual(sized["feeSpecVersion"], "kalshi-official-fees-verified-2026-12-03")
        self.assertAlmostEqual(sized["modelFee"], .532)
        self.assertAlmostEqual(sized["feeEstimate"], 0.57)


class LadderTests(unittest.TestCase):
    def test_complement_ordering_flooring_and_consumption(self):
        ladder = book()
        self.assertEqual(ladder["levels"], [
            {"ask": "0.20", "available": 10}, {"ask": "0.40", "available": 20},
            {"ask": "0.60", "available": 100}])
        result = consume(ladder, 35, 1)
        self.assertEqual([a["contracts"] for a in result["allocations"]], [10, 20, 5])
        self.assertEqual(result["contractCost"], 13)
        self.assertEqual(result["filledContracts"], 35)
        self.assertEqual(result["unfilledContracts"], 0)
        self.assertAlmostEqual(result["vwap"], 13/35)
        self.assertAlmostEqual(result["slippageCents"], (13/35-.2)*100)

    def test_fees_are_price_weighted_and_reserve_covers_micro_rounding(self):
        result = consume(book(), 35, 1)
        # .07 * (10*.2*.8 + 20*.4*.6 + 5*.6*.4) = .532
        self.assertAlmostEqual(result["modelFee"], .532)
        at_vwap = .07 * 35 * result["vwap"] * (1-result["vwap"])
        self.assertNotAlmostEqual(result["modelFee"], at_vwap)
        expected_bound = sum(
            (Decimal(".07")*Decimal(".01")*Decimal(a["ask"])*(1-Decimal(a["ask"]))).quantize(
                Decimal(".000001"), rounding="ROUND_CEILING")*100*a["contracts"] + Decimal(".01")
            for a in result["allocations"])
        self.assertEqual(Decimal(str(result["feeEstimate"])),
                         expected_bound.quantize(Decimal(".01"), rounding="ROUND_CEILING"))
        self.assertGreaterEqual(result["feeEstimate"], result["modelFee"])
        for schedule in ("unknown", "flat", "maker"):
            with self.assertRaises(ValueError):
                consume(book(), 1, 1, schedule)
        for n in (0, 1.5, 10001, True, "NaN"):
            with self.assertRaises(ValueError):
                consume(book(), n, 1)
        self.assertEqual(consume(book(), 1, 0)["modelFee"], 0)

    def test_partial_depth_never_claims_complete_hedge(self):
        result = hedge_ladder(100, 130, book(), 1)
        self.assertEqual((result["requestedContracts"], result["filledContracts"],
                          result["unfilledContracts"]), (230, 130, 100))
        self.assertFalse(result["fullySized"])
        self.assertTrue(result["liquidityLimited"])
        self.assertLess(result["netIfKalshiWins"], 0)
        at_edge = consume(book(), 130, 1)
        self.assertEqual(at_edge["unfilledContracts"], 0)
        self.assertTrue(at_edge["fullySized"])
        over_edge = consume(book(), 131, 1)
        self.assertEqual(over_edge["unfilledContracts"], 1)
        capped = hedge_ladder(100000, 100000, book(), 1)
        self.assertFalse(capped["fullySized"])

    def test_duplicate_malformed_and_capped_depth_stay_unverified(self):
        ladder = book([[".8", "10.99"], [".8", "12"], ["NaN", "10"], [".7", "1"], [True, 8]])
        self.assertFalse(ladder["complete"])
        self.assertEqual(ladder["levels"][0]["available"], 10)
        self.assertFalse(consume(ladder, 1, 1)["fullySized"])
        levels = [[str(Decimal(i)/10000), "1"] for i in range(1, 101)]
        capped = book(levels)
        self.assertEqual(len(capped["levels"]), BOOK_DEPTH)
        self.assertFalse(capped["complete"])
        self.assertEqual(book([[".9", ".99"]])["levels"], [])
        with self.assertRaises(ValueError):
            consume({"levels": [{"ask": ".7", "available": 2}, {"ask": ".3", "available": 2}]}, 1, 1)

    def test_budget_boundary_and_no_whole_contract_solution(self):
        result = optimize_ladder(100, 130, book(), 1)
        self.assertLessEqual(result["totalOutlay"], 100)
        self.assertEqual(result["minProfit"], min(result["netIfSportsbookWins"], result["netIfKalshiWins"]))
        self.assertIsNone(optimize_ladder(1, 130, book(), 1, 1))
        shallow = buy_ladder({"orderbook_fp": {"yes_dollars": [[".8", "10"]]}}, "no")
        limited = optimize_ladder(100, 130, shallow, 1)
        self.assertTrue(limited["liquidityLimited"])
        self.assertFalse(limited["fullySized"])

    def test_client_requests_bounded_depth_not_live_trading(self):
        client = KalshiClient()
        with patch.object(client, "_get", return_value={}) as get:
            client.orderbook("KXNBAGAME-FIXTURE")
        self.assertEqual(get.call_args.args[1], {"depth": 100})


class ReviewPersistenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.temp.name, "fixture.db")
        self.conn = init_db(self.path)
        self.conn.row_factory = sqlite3.Row
        self.client = FakeKalshi()

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def scan(self, event=None):
        scan_sport(self.client, self.conn, SPORT, [event or fixture_event()], now=NOW)
        return read_cross_platform(self.conn, NOW)["comparisons"][0]

    def data(self, comp):
        evidence = {k: "Sportsbook source text; exchange rule and comparison explanation." for k in FIELDS}
        evidence["sportsbookTermsUrl"] = "https://example.com/fixture-terms"
        return {"comparisonId": comp["id"], "evidenceVersion": comp["evidenceVersion"],
                "evidence": evidence, "compatible": True, "approve": True}

    def test_saved_review_invalidation_and_incompatible_state(self):
        comp = self.scan()
        data = self.data(comp)
        review = save_review(self.path, data, "offline-owner", NOW)
        self.assertTrue(review["approved"])
        history = list_review_history(self.conn, comp["id"])
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["event"], "saved")
        self.assertEqual(history[0]["review"]["reviewer"], "offline-owner")
        current = next(c for c in read_cross_platform(self.conn, NOW)["comparisons"] if c["id"] == comp["id"])
        self.assertTrue(current["review"]["approved"])
        self.assertTrue(any(s["net"] < 0 for s in current["riskAudit"]))
        data["evidence"]["push"] = "Changed push evidence; owner must reapprove."
        self.assertFalse(save_review(self.path, data, "offline-owner", NOW)["approved"])
        history = list_review_history(self.conn, comp["id"])
        self.assertEqual([r["event"] for r in history],
                         ["saved", "approval_invalidated", "saved"])
        self.assertEqual(history[1]["reason"], "review_evidence_changed")
        self.assertTrue(history[1]["review"]["approved"])
        self.assertFalse(history[2]["review"]["approved"])
        self.assertTrue(save_review(self.path, data, "offline-owner", NOW)["approved"])
        data["compatible"] = False
        self.assertEqual(save_review(self.path, data, "offline-owner", NOW)["status"], "incompatible")
        current = next(c for c in read_cross_platform(self.conn, NOW)["comparisons"] if c["id"] == comp["id"])
        self.assertEqual(current["researchState"], "incompatible")
        data["compatible"] = True
        data["evidenceVersion"] = "outdated"
        with self.assertRaises(ValueError):
            save_review(self.path, data, "offline-owner", NOW)

    def test_source_rule_changes_invalidate_without_mutating_history(self):
        comp = self.scan()
        save_review(self.path, self.data(comp), "offline-owner", NOW)
        payload = json.loads(self.conn.execute("SELECT payload FROM hedge_comparisons WHERE id=?", (comp["id"],)).fetchone()[0])
        payload["rulesSecondary"] += " Changed terms."
        self.assertNotEqual(evidence_version(payload), comp["evidenceVersion"])
        self.conn.execute("UPDATE hedge_comparisons SET payload=? WHERE id=?", (json.dumps(payload), comp["id"]))
        self.conn.commit()
        current = next(c for c in read_cross_platform(self.conn, NOW)["comparisons"] if c["id"] == comp["id"])
        self.assertFalse(current["review"]["approved"])
        self.assertEqual(list_review_history(self.conn, comp["id"])[0]["reason"],
                         "source_evidence_changed")
        changed = self.data(current)
        pending = save_review(self.path, changed, "offline-owner", NOW)
        self.assertFalse(pending["approved"])
        history = list_review_history(self.conn, comp["id"])
        self.assertEqual(history[-2]["event"], "approval_invalidated")
        self.assertEqual(history[-2]["reason"], "source_evidence_changed")
        self.assertEqual(history[-2]["evidenceVersion"], comp["evidenceVersion"])
        self.assertEqual(history[-2]["invalidatedByEvidenceVersion"], current["evidenceVersion"])
        for missing in FIELDS:
            data = self.data(current)
            del data["evidence"][missing]
            with self.assertRaises(ValueError):
                save_review(self.path, data, "offline-owner", NOW)

    def test_coverage_ladder_and_review_evidence_reach_sheet(self):
        self.client.markets = lambda sport: ([__import__("test_kalshi").fixture_market()], True)
        comp = self.scan()
        self.assertIn("partial", comp["coverageWarning"])
        save_review(self.path, self.data(comp), "offline-owner", NOW)
        with patch("urllib.request.urlopen", side_effect=AssertionError("No network")):
            result = calculate_saved(comp["id"], 100, self.path, NOW, requested_contracts=800)
            row = next(r for r in read_sheet(db_path=self.path, now=NOW)["rows"] if r["id"] == f"kalshi:{comp['id']}")
        self.assertEqual(result["sizing"]["unfilledContracts"], 300)
        self.assertIn("partial", result["coverageWarning"])
        self.assertEqual(json.loads(row["values"]["ladderEvidence"]), comp["ladder"])
        self.assertTrue(json.loads(row["values"]["reviewEvidence"])["approved"])
        self.assertEqual(row["values"]["riskMin"], min(r["net"] for r in comp["riskAudit"]))

    def test_strict_timestamps_and_comparison_time_rechecks(self):
        comp = self.scan()
        self.assertEqual(quote_status(comp, NOW), "snapshot")
        for key in ("sportsbookQuoteTime", "startTime", "observedAt", "snapshotExpiresAt"):
            changed = {**comp, key: strict_time(comp[key]).replace(tzinfo=None).isoformat()}
            self.assertEqual(quote_status(changed, NOW), "unknown", key)
            self.assertEqual(quote_status({**comp, key: "nonsense"}, NOW), "unknown")
        self.assertEqual(quote_status(comp, NOW+timedelta(seconds=31)), "stale")
        changed = {**comp, "sportsbookQuoteTime": (NOW-timedelta(seconds=301)).isoformat()}
        self.assertEqual(quote_status(changed, NOW), "stale")
        event = fixture_event()
        event["bookmakers"][0]["markets"][0]["last_update"] = NOW.replace(tzinfo=None).isoformat()
        self.assertEqual(self.scan(event)["sportsbookFreshness"], "unknown")

    def test_legacy_records_never_reconstruct_missing_depth(self):
        comp = self.scan()
        payload = json.loads(self.conn.execute("SELECT payload FROM hedge_comparisons WHERE id=?", (comp["id"],)).fetchone()[0])
        del payload["ladder"]
        payload.pop("coverageWarning")
        self.conn.execute("UPDATE hedge_comparisons SET payload=? WHERE id=?", (json.dumps(payload), comp["id"]))
        self.conn.commit()
        before = Path(self.path).read_bytes()
        sized = calculate_saved(comp["id"], 100, self.path, NOW)
        self.assertNotIn("allocations", sized["sizing"])
        self.assertIn("Legacy", sized["coverageWarning"])
        with self.assertRaises(ValueError):
            calculate_saved(comp["id"], 100, self.path, NOW, requested_contracts=200)
        self.assertEqual(Path(self.path).read_bytes(), before)

    def test_old_backup_migrates_additive_review_table_and_keeps_hold(self):
        self.scan()
        self.conn.execute("DROP TABLE settlement_reviews")
        self.conn.execute("UPDATE schema_meta SET value='6' WHERE key='schema_version'")
        self.conn.commit()
        source, target = os.path.join(self.temp.name, "backup.db"), os.path.join(self.temp.name, "restored.db")
        backup(self.path, source)
        restore(target, source, offline=True, accept_snapshot_history=True)
        restored = sqlite3.connect(target)
        try:
            self.assertEqual(restored.execute("SELECT count(*) FROM settlement_reviews").fetchone()[0], 0)
            self.assertEqual(restored.execute(
                "SELECT count(*) FROM settlement_review_revisions"
            ).fetchone()[0], 0)
            self.assertEqual(restored.execute("SELECT count(*) FROM hedge_comparisons").fetchone()[0], 2)
        finally:
            restored.close()

    def test_backup_from_previous_schema_migrates_current_review_into_history(self):
        comp = self.scan()
        saved = save_review(self.path, self.data(comp), "offline-owner", NOW)
        self.conn.execute("DROP TABLE settlement_review_revisions")
        self.conn.execute("UPDATE schema_meta SET value='10' WHERE key='schema_version'")
        self.conn.commit()
        self.conn.close()
        source = os.path.join(self.temp.name, "previous-schema.db")
        target = os.path.join(self.temp.name, "migrated-history.db")
        backup(self.path, source)
        restore(target, source, offline=True, accept_snapshot_history=True)
        restored = init_db(target, allow_create=False)
        try:
            history = list_review_history(restored, comp["id"])
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["event"], "legacy_snapshot")
            self.assertEqual(history[0]["review"], saved)
            self.assertEqual(history[0]["reviewer"], "offline-owner")
        finally:
            restored.close()

    def test_review_history_is_append_only_and_survives_backup_restore(self):
        comp = self.scan()
        data = self.data(comp)
        save_review(self.path, data, "offline-owner", NOW)
        data["evidence"]["push"] = "New push evidence."
        save_review(self.path, data, "offline-owner", NOW)
        expected = list_review_history(self.conn, comp["id"])
        self.assertEqual(len(expected), 3)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "UPDATE settlement_review_revisions SET reviewer='forged' WHERE id=?",
                (expected[0]["id"],),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "DELETE FROM settlement_review_revisions WHERE id=?",
                (expected[0]["id"],),
            )
        self.conn.rollback()
        snapshot = os.path.join(self.temp.name, "history-backup.db")
        target = os.path.join(self.temp.name, "history-restored.db")
        backup(self.path, snapshot)
        restore(target, snapshot, offline=True, accept_snapshot_history=True)
        restored = init_db(target, allow_create=False)
        try:
            self.assertEqual(list_review_history(restored, comp["id"]), expected)
        finally:
            restored.close()

    def test_dashboard_bounds_expanded_evidence_without_losing_stored_history(self):
        comp = self.scan()
        data = self.data(comp)
        # Near-limit multi-byte evidence is valid, but JSON's default escaping
        # can expand it beyond six times its displayed size.
        for field in FIELDS:
            if field != "sportsbookTermsUrl":
                data["evidence"][field] = "界" * 2900
        saved = save_review(self.path, data, "offline-owner", NOW)
        raw = self.conn.execute("SELECT payload FROM hedge_comparisons WHERE id=?", (comp["id"],)).fetchone()[0]
        for i in range(500):
            cid = self.conn.execute(
                "INSERT INTO hedge_comparisons(fingerprint,sport,observed_at,payload) VALUES(?,?,?,?)",
                (f"large-evidence-{i}", SPORT, NOW.isoformat(), raw)).lastrowid
            self.conn.execute("INSERT INTO settlement_reviews(comparison_id,payload) VALUES(?,?)",
                              (cid, json.dumps(saved)))
        self.conn.commit()
        result = read_cross_platform(self.conn, NOW)
        self.assertTrue(result["kalshi"]["comparisonLimitReached"])
        self.assertEqual(result["kalshi"]["comparisonsTotal"], 502)
        self.assertEqual(result["kalshi"]["comparisonsShown"], len(result["comparisons"]))
        self.assertLess(len(result["comparisons"]), 500)
        self.assertLessEqual(len(json.dumps(result["comparisons"]).encode()), MAX_COMPARISON_BYTES)
        self.assertIn("bounded", result["kalshi"]["message"])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM hedge_comparisons").fetchone()[0], 502)


if __name__ == "__main__":
    unittest.main()
