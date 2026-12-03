import sqlite3
import unittest

from src.arb_alert_bot import init_db
from src.positions_ledger import (
    create_account, create_position, edit_draft, export_csv, import_confirm,
    import_preview, post_position, record_cash_entry, reverse_entry,
    settle_position, snapshot,
)


def account_payload(**overrides):
    data = {
        "name": "Book A", "platform": "sportsbook", "openingBalanceCents": 10000,
        "openingAt": "2026-01-01T00:00:00Z", "cashVerified": True,
        "exposureLimitCents": 8000, "timezone": "America/New_York",
        "idempotencyKey": "account-a",
    }
    return {**data, **overrides}


def position_payload(account_id, **overrides):
    data = {
        "accountId": account_id, "kind": "sportsbook_bet", "event": "Example game",
        "market": "moneyline", "selection": "Home", "placedAt": "2026-08-02T20:00:00-04:00",
        "stakeCents": 2500, "feeCents": 100, "taxCategory": "unknown",
        "idempotencyKey": "position-a", "evidenceRef": "statement.pdf",
    }
    return {**data, **overrides}


class PositionsLedgerTests(unittest.TestCase):
    def setUp(self):
        self.conn = init_db(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.account_id = create_account(self.conn, account_payload())

    def tearDown(self):
        self.conn.close()

    def test_idempotent_drafts_posting_and_exposure_are_distinct(self):
        self.assertEqual(create_account(self.conn, account_payload()), self.account_id)
        pid = create_position(self.conn, position_payload(self.account_id))
        self.assertEqual(create_position(self.conn, position_payload(self.account_id)), pid)
        before = snapshot(self.conn)["accounts"][0]
        self.assertEqual(before["cashBalanceCents"], 10000)
        self.assertEqual(before["committedCents"], 0)
        edit_draft(self.conn, pid, {"stakeCents": 3000, "feeCents": 100})
        post_position(self.conn, pid, {})
        after = snapshot(self.conn)["accounts"][0]
        self.assertEqual(after["cashBalanceCents"], 6900)
        self.assertEqual(after["committedCents"], 3100)
        self.assertEqual(after["totalRecordedFundsCents"], 10000)
        with self.assertRaisesRegex(ValueError, "exposure limit"):
            second = create_position(self.conn, position_payload(
                self.account_id, idempotencyKey="position-b", stakeCents=5000))
            post_position(self.conn, second, {})

    def test_partial_settlement_tracks_gross_payout_and_net_after_fees(self):
        pid = create_position(self.conn, position_payload(self.account_id))
        post_position(self.conn, pid, {})
        settle_position(self.conn, pid, {
            "outcome": "partial", "payoutCents": 1200,
            "settledAt": "2026-08-03T12:00:00Z",
        })
        # Duplicate confirmation is safe and does not add a second payout.
        settle_position(self.conn, pid, {
            "outcome": "partial", "payoutCents": 1200,
            "settledAt": "2026-08-03T12:00:00Z",
        })
        pos = snapshot(self.conn)["positions"][0]
        self.assertEqual(pos["payout_cents"] - pos["stake_cents"] - pos["fee_cents"], -1400)
        self.assertEqual(snapshot(self.conn)["accounts"][0]["cashBalanceCents"], 8600)

    def test_push_and_void_require_principal_return(self):
        pid = create_position(self.conn, position_payload(self.account_id))
        post_position(self.conn, pid, {})
        with self.assertRaisesRegex(ValueError, "push must return"):
            settle_position(self.conn, pid, {"outcome": "push", "payoutCents": 2000,
                "settledAt": "2026-08-03T12:00:00Z"})
        settle_position(self.conn, pid, {"outcome": "void", "payoutCents": 2500,
            "settledAt": "2026-08-03T12:00:00Z"})
        self.assertEqual(snapshot(self.conn)["accounts"][0]["cashBalanceCents"], 9900)

    def test_cash_entries_and_reversals_append_instead_of_rewriting(self):
        entry = record_cash_entry(self.conn, {
            "accountId": self.account_id, "kind": "deposit", "amountCents": 500,
            "occurredAt": "2026-08-04T00:00:00Z", "idempotencyKey": "deposit-1",
        })
        reversal = reverse_entry(self.conn, entry, {
            "occurredAt": "2026-08-04T01:00:00Z", "note": "Statement corrected",
            "idempotencyKey": "reverse-1",
        })
        self.assertNotEqual(entry, reversal)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0], 2)
        self.assertEqual(snapshot(self.conn)["accounts"][0]["cashBalanceCents"], 10000)

    def test_withdrawal_retry_is_idempotent_after_cash_has_been_spent(self):
        payload = {
            "accountId": self.account_id, "kind": "withdrawal", "amountCents": 10000,
            "occurredAt": "2026-08-04T00:00:00Z", "idempotencyKey": "withdraw-all",
        }
        first = record_cash_entry(self.conn, payload)
        self.assertEqual(record_cash_entry(self.conn, payload), first)
        self.assertEqual(snapshot(self.conn)["accounts"][0]["cashBalanceCents"], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0], 1)

    def test_cash_adjustments_are_signed_but_cannot_overdraw(self):
        before = record_cash_entry(self.conn, {
            "accountId": self.account_id, "kind": "adjustment", "direction": "decrease",
            "amountCents": 500, "occurredAt": "2026-08-04T00:00:00Z",
            "idempotencyKey": "adjust-down", "note": "Statement correction",
        })
        self.assertTrue(before)
        self.assertEqual(snapshot(self.conn)["accounts"][0]["cashBalanceCents"], 9500)
        with self.assertRaisesRegex(ValueError, "insufficient"):
            record_cash_entry(self.conn, {
                "accountId": self.account_id, "kind": "adjustment", "direction": "decrease",
                "amountCents": 20000, "occurredAt": "2026-08-04T00:00:00Z",
                "idempotencyKey": "overdraw-adjustment",
            })

    def test_position_must_use_matching_sportsbook_or_exchange_account(self):
        exchange = create_account(self.conn, account_payload(
            name="Exchange A", platform="exchange", idempotencyKey="exchange-a"))
        with self.assertRaisesRegex(ValueError, "matching the position type"):
            create_position(self.conn, position_payload(exchange, idempotencyKey="wrong-account"))

    def test_reversing_a_position_appends_reversals_for_all_its_cash_entries(self):
        pid = create_position(self.conn, position_payload(self.account_id))
        post_position(self.conn, pid, {})
        settle_position(self.conn, pid, {
            "outcome": "partial", "payoutCents": 3000,
            "settledAt": "2026-08-03T12:00:00Z",
        })
        original_count = self.conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0]
        stake_entry = self.conn.execute(
            "SELECT id FROM ledger_entries WHERE position_id=? AND kind='position_stake'", (pid,)
        ).fetchone()[0]
        reverse_entry(self.conn, stake_entry, {
            "occurredAt": "2026-08-04T00:00:00Z", "note": "Statement correction",
            "idempotencyKey": "position-correction",
        })
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ledger_entries").fetchone()[0], original_count * 2)
        self.assertEqual(snapshot(self.conn)["accounts"][0]["cashBalanceCents"], 10000)
        self.assertEqual(snapshot(self.conn)["positions"][0]["status"], "reversed")

    def test_import_preview_and_confirm_are_idempotent_and_create_drafts(self):
        exchange = create_account(self.conn, account_payload(
            name="Exchange import", platform="exchange", idempotencyKey="exchange-import"))
        content = ("account_id,kind,placed_at,stake_cents,fee_cents,external_ref,tax_category\n"
                   f"{exchange},kalshi_fill,2026-08-02T20:00:00Z,500,25,FILL-1,unknown\n")
        preview = import_preview(self.conn, {"csv": content})
        self.assertTrue(preview["canConfirm"])
        first = import_confirm(self.conn, {"csv": content})
        second = import_confirm(self.conn, {"csv": content})
        self.assertEqual(first["created"], 1)
        self.assertEqual(second["created"], 1)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM ledger_positions").fetchone()[0], 1)
        self.assertEqual(snapshot(self.conn)["positions"][0]["status"], "draft")

    def test_export_uses_timezone_and_keeps_unknown_category_and_formula_safe(self):
        pid = create_position(self.conn, position_payload(
            self.account_id, event="=HYPERLINK(\"bad\")", idempotencyKey="formula-row"))
        post_position(self.conn, pid, {})
        settle_position(self.conn, pid, {
            "outcome": "win", "payoutCents": 4000, "taxCategory": "unknown",
            "settledAt": "2026-08-03T12:00:00Z",
        })
        report = export_csv(self.conn, 2026, "America/New_York")
        self.assertIn("gross_winnings_cents", report)
        self.assertIn("unknown", report)
        self.assertIn("'=HYPERLINK", report)
        self.assertIn("4000,4000,2500,1500,0", report)
        self.assertNotIn("HYPERLINK(\"bad\")", report)
        self.assertEqual(export_csv(self.conn, 2025, "UTC").count("\n"), 1)


if __name__ == "__main__":
    unittest.main()
