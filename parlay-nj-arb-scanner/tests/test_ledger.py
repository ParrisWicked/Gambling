import csv
import io
import tempfile
import unittest
from pathlib import Path

from src.arb_alert_bot import init_db
from src.ledger import command, get_snapshot
from src.ledger_import_export import report
from src.store import SCHEMA_VERSION
from src.store_backup import backup, inspect_backup, restore


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Path(self.temp.name) / "scanner.sqlite3"
        self.conn = init_db(str(self.db))
        self.sequence = 0

    def tearDown(self):
        self.conn.close()
        self.temp.cleanup()

    def call(self, action, data, key=None):
        self.sequence += 1
        return command(self.conn, {
            "action": action, "idempotencyKey": key or f"ledger-key-{self.sequence:08}",
            "data": data,
        }, "verified-owner-subject")

    def account(self, platform="sportsbook", opening=10000):
        return self.call("account", {
            "name": "Owner test account", "platform": platform, "openingCents": opening,
            "occurredAt": "2026-01-01T12:00:00-05:00", "evidence": "statement-001",
        })["id"]

    def fill(self, account_id, *, reference="fill-001", amount=2500, kind="sportsbook_bet"):
        return self.call("post", {
            "accountId": account_id, "kind": kind, "occurredAt": "2026-01-02T12:00:00-05:00",
            "externalRef": reference, "amountCents": amount, "feeCents": 50,
            "label": "Actual side A", "groupId": "hedge-1",
            "contracts": 5 if kind == "kalshi_fill" else 0, "evidence": "fill-confirmation",
        })

    def test_explicit_opening_unknown_vs_zero_and_no_quoted_funds(self):
        unknown = self.account(opening=None)
        explicit_zero = self.account(opening=0)
        snap = get_snapshot(self.conn)
        by_id = {a["id"]: a for a in snap["accounts"]}
        self.assertFalse(by_id[unknown]["openingKnown"])
        self.assertEqual(by_id[unknown]["availableCents"], 0)
        self.assertTrue(by_id[explicit_zero]["openingKnown"])
        self.assertEqual(by_id[explicit_zero]["availableCents"], 0)
        self.assertFalse(by_id[explicit_zero]["complete"])
        self.assertEqual(snap["positions"], [])

    def test_idempotency_and_external_reference_prevent_duplicate_money(self):
        aid = self.account()
        key = "retry-command-0001"
        command_data = {
            "accountId": aid, "kind": "deposit", "occurredAt": "2026-01-02T12:00:00Z",
            "externalRef": "deposit-001", "amountCents": 1250,
        }
        first = self.call("post", command_data, key)
        self.assertEqual(self.call("post", command_data, key), first)
        self.call("post", command_data)
        self.assertEqual(get_snapshot(self.conn)["accounts"][0]["availableCents"], 11250)
        with self.assertRaisesRegex(ValueError, "different contents"):
            self.call("post", {**command_data, "amountCents": 1500})
        with self.assertRaisesRegex(ValueError, "different contents"):
            self.call("post", {**command_data, "amountCents": 1500}, key)

    def test_fills_partial_settlement_and_principal_are_separate(self):
        aid = self.account()
        fill = self.fill(aid)
        after_fill = get_snapshot(self.conn)["accounts"][0]
        self.assertEqual(after_fill["availableCents"], 7450)
        self.assertEqual(after_fill["committedCents"], 2500)
        self.assertEqual(after_fill["realizedCents"], -50)
        self.call("post", {
            "accountId": aid, "kind": "settlement", "occurredAt": "2026-01-03T12:00:00Z",
            "externalRef": "settlement-partial", "positionId": fill["id"],
            "basisCents": 1000, "proceedsCents": 1400, "feeCents": 25, "outcome": "partial",
        })
        snap = get_snapshot(self.conn)
        self.assertEqual(snap["accounts"][0]["availableCents"], 8825)
        self.assertEqual(snap["accounts"][0]["committedCents"], 1500)
        self.assertEqual(snap["accounts"][0]["realizedCents"], 325)
        position = snap["positions"][0]
        self.assertEqual(position["remainingCents"], 1500)
        self.assertEqual(position["status"], "partial")
        with self.assertRaisesRegex(ValueError, "Use partial"):
            self.call("post", {
                "accountId": aid, "kind": "settlement", "occurredAt": "2026-01-04T12:00:00Z",
                "externalRef": "bad-full", "positionId": fill["id"],
                "basisCents": 1000, "proceedsCents": 1000, "outcome": "push",
            })
        self.call("post", {
            "accountId": aid, "kind": "settlement", "occurredAt": "2026-01-04T12:00:00Z",
            "externalRef": "settlement-push", "positionId": fill["id"],
            "basisCents": 1500, "proceedsCents": 1500, "outcome": "push",
        })
        snap = get_snapshot(self.conn)
        self.assertEqual(snap["accounts"][0]["committedCents"], 0)
        self.assertEqual(snap["accounts"][0]["realizedCents"], 325)
        entries = {e["externalRef"]: e for e in snap["entries"]}
        self.assertEqual(entries["settlement-partial"]["principalCents"], 1000)
        self.assertEqual(entries["settlement-partial"]["grossWinningsCents"], 400)

    def test_push_void_and_loss_settlement_amounts(self):
        aid = self.account()
        for index, (outcome, proceeds, expected) in enumerate([
            ("push", 2500, 0), ("void", 2500, 0), ("loss", 0, -2500),
        ]):
            fill = self.fill(aid, reference=f"fill-{index}", amount=2500)
            self.call("post", {
                "accountId": aid, "kind": "settlement", "occurredAt": "2026-01-04T12:00:00Z",
                "externalRef": f"result-{index}", "positionId": fill["id"],
                "basisCents": 2500, "proceedsCents": proceeds, "outcome": outcome,
            })
        snap = get_snapshot(self.conn)
        self.assertEqual(sum(e["realizedCents"] for e in snap["entries"]), -2650)
        self.assertEqual(sum(e["grossLossesCents"] for e in snap["entries"]), 2500)

    def test_correction_is_an_audited_signed_reversal_and_cannot_edit_history(self):
        aid = self.account()
        fill = self.fill(aid)
        self.call("post", {
            "accountId": aid, "kind": "settlement", "occurredAt": "2026-01-03T12:00:00Z",
            "externalRef": "settlement", "positionId": fill["id"],
            "basisCents": 2500, "proceedsCents": 0, "outcome": "loss",
        })
        with self.assertRaisesRegex(ValueError, "settlements"):
            self.call("reverse", {"entryId": fill["id"], "occurredAt": "2026-01-04T12:00:00Z", "note": "Correction"})
        settlement = next(e for e in get_snapshot(self.conn)["entries"] if e["kind"] == "settlement")
        reversal = self.call("reverse", {"entryId": settlement["id"],
                                         "occurredAt": "2026-01-04T12:00:00Z",
                                         "note": "Statement corrected", "evidence": "corrected-statement"})
        reversed_settlement = next(e for e in get_snapshot(self.conn)["entries"] if e["id"] == reversal["id"])
        self.assertEqual(reversed_settlement["cashDeltaCents"], -settlement["cashDeltaCents"])
        self.assertEqual(reversed_settlement["realizedCents"], -settlement["realizedCents"])
        self.assertEqual(get_snapshot(self.conn)["accounts"][0]["committedCents"], 2500)
        with self.assertRaisesRegex(Exception, "append-only"):
            self.conn.execute("UPDATE ledger_entries SET payload='{}'")

    def test_allocation_limits_block_unknown_and_warn_or_block_configured_limits(self):
        aid = self.account()
        self.call("account_update", {
            "accountId": aid, "name": "Owner test account", "complete": True,
            "statementAt": "2026-01-05T12:00:00Z", "evidence": "statement-002",
            "maxPositionCents": 1000, "maxExposureCents": 5000, "limitMode": "warn",
        })
        result = self.call("allocation_check", {"allocations": [{"accountId": aid, "amountCents": 1500}]})
        self.assertTrue(result["allowed"])
        self.assertTrue(any("warn" in warning for warning in result["warnings"]))
        self.call("account_update", {
            "accountId": aid, "name": "Owner test account", "complete": True,
            "statementAt": "2026-01-06T12:00:00Z", "evidence": "statement-003",
            "maxPositionCents": 1000, "maxExposureCents": 5000, "limitMode": "block",
        })
        result = self.call("allocation_check", {"allocations": [{"accountId": aid, "amountCents": 1500}]})
        self.assertFalse(result["allowed"])
        unknown = self.account(opening=None)
        result = self.call("allocation_check", {"allocations": [{"accountId": unknown, "amountCents": 1}]})
        self.assertFalse(result["allowed"])

    def test_drafts_are_versioned_and_post_once(self):
        aid = self.account()
        entry = {"accountId": aid, "kind": "deposit", "occurredAt": "2026-01-02T00:00:00Z",
                 "externalRef": "draft-deposit", "amountCents": 50}
        draft = self.call("draft_save", {"version": 0, "entry": entry})
        self.assertEqual(draft["version"], 1)
        updated = self.call("draft_save", {"id": draft["id"], "version": 1,
                                           "entry": {**entry, "amountCents": 75}})
        self.assertEqual(updated["version"], 2)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.call("draft_save", {"id": draft["id"], "version": 1, "entry": entry})
        posted = self.call("draft_post", {"id": draft["id"], "version": 2})
        self.assertEqual(self.call("draft_post", {"id": draft["id"], "version": 2}), posted)
        self.assertEqual(get_snapshot(self.conn)["accounts"][0]["availableCents"], 10075)
        self.assertEqual(get_snapshot(self.conn)["drafts"], [])

    def test_import_preview_is_frozen_idempotent_and_correction_safe(self):
        aid = self.account()
        header = ["accountId", "kind", "occurredAt", "externalRef", "amountCents", "evidence"]
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(header)
        writer.writerow([aid, "deposit", "2026-01-02T00:00:00Z", "import-1", "101", "stmt"])
        preview = self.call("import_preview", {"csv": output.getvalue()})
        self.assertEqual(len(preview["rows"]), 1)
        posted = self.call("import_confirm", {"id": preview["id"]})
        self.assertEqual(posted["posted"], 1)
        self.assertEqual(self.call("import_confirm", {"id": preview["id"]}), posted)
        self.assertEqual(get_snapshot(self.conn)["accounts"][0]["availableCents"], 10101)
        self.assertEqual(self.call("import_preview", {"csv": output.getvalue()})["duplicates"], 1)
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(header)
        writer.writerow([aid, "deposit", "2026-01-02T00:00:00Z", "formula", "=1+1", "stmt"])
        with self.assertRaisesRegex(ValueError, "integer cents"):
            self.call("import_preview", {"csv": output.getvalue()})

    def test_category_unknown_until_review_and_year_timezone_export(self):
        aid = self.account()
        self.fill(aid, reference="classified")
        self.call("post", {
            "accountId": aid, "kind": "deposit", "occurredAt": "2026-01-01T18:00:00Z",
            "externalRef": "entered-later-but-occurred-earlier", "amountCents": 100,
        })
        snap = get_snapshot(self.conn)
        entry = next(e for e in snap["entries"] if e["externalRef"] == "classified")
        self.assertFalse(entry["categoryReviewed"])
        self.call("classify", {"entryId": entry["id"], "category": "sportsbook",
                               "reviewed": True, "evidence": "adviser review"})
        data = report(self.conn, 2026, "America/New_York")
        exported = next(r for r in data["rows"] if r["entryId"] == entry["id"])
        self.assertEqual(exported["category"], "sportsbook")
        self.assertEqual(exported["amountCents"], "2500")
        self.assertEqual(exported["feeCents"], "50")
        self.assertEqual(exported["realizedCents"], "-50")
        local_dates = [r["occurredAtUTC"] for r in data["rows"]]
        self.assertEqual(local_dates, sorted(local_dates))
        self.assertEqual(data["timezone"], "America/New_York")
        self.assertTrue(any(r["platform"] == "sportsbook" for r in data["summaries"]))
        kiritimati = report(self.conn, 2026, "Pacific/Kiritimati")
        self.assertTrue(any(r["entryId"] == entry["id"] for r in kiritimati["rows"]))
        self.assertTrue(any(r["kind"] == "opening" for r in kiritimati["rows"]))
        with self.assertRaisesRegex(ValueError, "IANA"):
            report(self.conn, 2026, "Not/AZone")

    def test_schema_backup_and_isolated_restore_keep_the_journal(self):
        aid = self.account()
        fill = self.fill(aid)
        backup_path = Path(self.temp.name) / "backup.sqlite3"
        manifest = backup(self.db, backup_path)
        self.assertTrue(manifest["tables"]["ledger_entries"]["rows"] >= 2)
        self.assertEqual(inspect_backup(backup_path), manifest)
        target = Path(self.temp.name) / "restored.sqlite3"
        result = restore(target, backup_path, offline=True, accept_snapshot_history=True)
        self.assertIsNone(result["previousStoreBackup"])
        restored = init_db(str(target), allow_create=False)
        try:
            snapshot = get_snapshot(restored)
            self.assertEqual(len(snapshot["entries"]), 2)
            self.assertEqual(snapshot["positions"][0]["id"], fill["id"])
            self.assertEqual(restored.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],
                             str(SCHEMA_VERSION))
            self.assertIsNotNone(restored.execute("SELECT value FROM schema_meta WHERE key='recovery_hold_until'").fetchone())
        finally:
            restored.close()


if __name__ == "__main__":
    unittest.main()
