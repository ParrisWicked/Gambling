"""Local SQLite coordination shared by the scanner and offline recovery tools."""

import fcntl
import sqlite3
from pathlib import Path

try:
    from .spending_schema import BUDGET_COLUMNS
    from .ledger_schema import LEDGER_COLUMNS
    from .promotion_schema import PROMOTION_COLUMNS
    from .settlement_schema import REVIEW_HISTORY_COLUMNS
except ImportError:  # Script execution: python src/arb_alert_bot.py
    from spending_schema import BUDGET_COLUMNS
    from ledger_schema import LEDGER_COLUMNS
    from promotion_schema import PROMOTION_COLUMNS
    from settlement_schema import REVIEW_HISTORY_COLUMNS

SCHEMA_VERSION = 11
RECOVERY_WINDOW = 24 * 60 * 60
REQUIRED_COLUMNS = {
    "settlement_reviews": {"comparison_id", "payload"},
    **REVIEW_HISTORY_COLUMNS,
    "event_snapshots": {"id", "event_id", "sport", "captured_at", "payload"},
    "schema_meta": {"key", "value"},
    "seen_arbs": {
        "fingerprint", "sport", "matchup", "market_label", "book_a", "side_a",
        "price_a", "book_b", "side_b", "price_b", "roi_pct", "real_profit",
        "last_alerted_at", "alert_count",
    },
    "scan_runs": {
        "id", "ran_at", "sport", "status", "events_found", "arbs_detected",
        "new_alerts_sent", "credits_used", "credits_remaining", "error_message",
    },
    "observations": {
        "id", "fingerprint", "sport", "matchup", "market_label", "start_time",
        "observed_at", "payload",
    },
    "dashboard_scan_jobs": {
        "id", "started", "finished", "state", "pid", "birth", "message", "baseline",
    },
    "hedge_comparisons": {"id", "fingerprint", "sport", "observed_at", "payload"},
    "kalshi_scan_runs": {
        "id", "ran_at", "sport", "status", "markets_matched", "comparisons_saved", "message",
    },
    **BUDGET_COLUMNS,
    **LEDGER_COLUMNS,
    **PROMOTION_COLUMNS,
}
LEGACY_V9_LEDGER_COLUMNS = {
    "ledger_accounts": {
        "id", "name", "platform", "opening_balance_cents", "opening_at",
        "cash_verified", "exposure_limit_cents", "timezone", "idempotency_key",
        "created_at", "updated_at",
    },
    "ledger_positions": {
        "id", "account_id", "group_id", "kind", "status", "event", "market",
        "selection", "external_ref", "placed_at", "stake_cents", "fee_cents",
        "payout_cents", "outcome", "tax_category", "tax_reviewed",
        "evidence_ref", "idempotency_key", "created_at", "updated_at",
    },
    "ledger_entries": {
        "id", "account_id", "kind", "amount_cents", "position_id", "occurred_at",
        "note", "category", "category_reviewed", "evidence_ref", "reversal_of",
        "idempotency_key", "created_at",
    },
}


def is_supported_v9_store(conn):
    """Recognize the prior normalized ledger without rewriting its financial tables."""
    version = conn.execute(
        "SELECT value FROM schema_meta WHERE key='schema_version'"
    ).fetchone()
    if version is None or str(version[0]) != "9":
        return False
    for table, required in LEGACY_V9_LEDGER_COLUMNS.items():
        columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        if not required <= columns:
            return False
    return True


def lease(path, exclusive=False):
    """Nonblocking lifetime lock; never unlink this stable coordination file."""
    path = Path(path).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(str(path) + ".maintenance.lock", "a")
    try:
        fcntl.flock(handle, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        raise RuntimeError("Scanner store is in use or being restored. Stop all scanner/API workers and retry.") from None
    return handle


class StoreConnection(sqlite3.Connection):
    """Keep maintenance excluded until SQLite has actually closed."""

    _lease = None

    def close(self):
        try:
            super().close()
        finally:
            if self._lease is not None:
                self._lease.close()
                self._lease = None

    def __del__(self):
        # sqlite3 may construct an object then fail before its C initializer
        # finishes (for example mode=rw against a missing file).
        try:
            self.close()
        except sqlite3.ProgrammingError:
            pass


def connect_store(path, *, create=False, readonly=False):
    if str(path) == ":memory:":
        return sqlite3.connect(":memory:", factory=StoreConnection)
    path = Path(path).expanduser().resolve()
    guard = lease(path)
    try:
        if not create and not path.is_file():
            raise sqlite3.OperationalError(
                "Scanner store is missing. Restore a verified backup; only a genuinely new "
                "installation should use python -m src.store_backup initialize --confirm-empty-history."
            )
        mode = "ro" if readonly else ("rwc" if create else "rw")
        conn = sqlite3.connect(path.as_uri() + f"?mode={mode}", uri=True,
                               timeout=30, factory=StoreConnection)
        conn._lease = guard
        return conn
    except BaseException:
        guard.close()
        raise


def validate_store(conn, *, allow_previous=False):
    """Fail closed on damaged/missing history or attempt-limit tables."""
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise RuntimeError("SQLite integrity check failed; restore a verified backup.")
    version = conn.execute(
        "SELECT value FROM schema_meta WHERE key='schema_version'"
    ).fetchone()
    schema_version = int(version[0]) if version is not None else None
    allowed = {SCHEMA_VERSION, 10, 9, 8, 7, 6, 5, 4} if allow_previous else {SCHEMA_VERSION}
    if schema_version == 9 and is_supported_v9_store(conn):
        allowed.add(9)
    if schema_version not in allowed:
        raise RuntimeError("Unsupported store schema; migrate with the matching scanner before backing up.")
    for table, required in REQUIRED_COLUMNS.items():
        if schema_version == 9 and is_supported_v9_store(conn) and table in LEDGER_COLUMNS:
            continue
        if int(version[0]) < 8 and table in LEDGER_COLUMNS:
            continue
        if int(version[0]) < 10 and table in PROMOTION_COLUMNS:
            continue
        if int(version[0]) < 7 and table == "settlement_reviews":
            continue
        if int(version[0]) < 11 and table in REVIEW_HISTORY_COLUMNS:
            continue
        if int(version[0]) == 4 and table == "event_snapshots":
            continue
        if int(version[0]) < 6 and table in BUDGET_COLUMNS:
            continue
        columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
        if not required <= columns:
            raise RuntimeError(f"Store is missing required {table} data/schema; restore a verified backup.")
    if schema_version == 9 and is_supported_v9_store(conn):
        for table, required in LEGACY_V9_LEDGER_COLUMNS.items():
            columns = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
            if not required <= columns:
                raise RuntimeError("Store is missing required legacy ledger history; restore a verified backup.")


def recovery_hold(conn):
    row = conn.execute(
        "SELECT value FROM schema_meta WHERE key='recovery_hold_until'"
    ).fetchone()
    if row is None:
        return 0.0
    value = float(row[0])
    if not (0 <= value < float("inf")):
        raise RuntimeError("Invalid recovery spending safeguard; operator intervention required.")
    return value
