"""Saved comparison projection and calculator. Read-only SQLite, no network."""

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .arb_alert_bot import MAX_QUOTE_AGE_SECONDS, _as_utc_datetime, _safe_error, runtime_path
from .hedging import hedge_existing
from .kalshi import SERIES, SNAPSHOT_SECONDS, MAX_ORDERBOOKS


def quote_status(payload, now):
    start = _as_utc_datetime(payload["startTime"])
    deadline = _as_utc_datetime(payload["snapshotExpiresAt"])
    if not start or start <= now or not deadline or deadline <= now:
        return "stale"
    quote = _as_utc_datetime(payload.get("sportsbookQuoteTime"))
    if not quote or payload["sportsbookFreshness"] != "fresh":
        return "unknown"
    age = (now - quote).total_seconds()
    if age > MAX_QUOTE_AGE_SECONDS:
        return "stale"
    # REST receipt time isn't the exchange's last price update.
    return "snapshot" if age >= -30 else "unknown"


def read_cross_platform(conn=None, now=None):
    now = now or datetime.now(timezone.utc)
    result = {
        "kalshi": {
            "supportedSports": list(SERIES), "snapshotSeconds": SNAPSHOT_SECONDS,
            "maxOrderbooksPerSport": MAX_ORDERBOOKS, "requiresTradingKey": False,
            "status": "not_scanned", "lastScanAt": None,
            "message": "No Kalshi comparisons saved yet. The next explicitly requested scan checks NBA/NHL game-winner markets. No trading key is needed.",
            "runs": [],
        },
        "comparisons": [],
    }
    if conn is None:
        return result
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"hedge_comparisons", "kalshi_scan_runs"}.issubset(tables):
        return result
    rows = conn.execute("SELECT * FROM kalshi_scan_runs ORDER BY id DESC LIMIT 20").fetchall()
    result["kalshi"]["runs"] = [{
        "id": row["id"], "sport": row["sport"], "ranAt": row["ran_at"],
        "status": row["status"], "marketsMatched": row["markets_matched"],
        "comparisonsSaved": row["comparisons_saved"], "message": _safe_error(row["message"]),
    } for row in rows]
    if rows:
        result["kalshi"].update(status=rows[0]["status"], lastScanAt=rows[0]["ran_at"],
                               message=_safe_error(rows[0]["message"]))
    for row in conn.execute("SELECT * FROM hedge_comparisons ORDER BY observed_at DESC,id DESC LIMIT 500"):
        payload = json.loads(row["payload"])
        result["comparisons"].append({
            **payload, "id": row["id"], "fingerprint": row["fingerprint"],
            "quoteStatus": quote_status(payload, now),
        })
    return result


def calculate_saved(comparison_id, stake, db_path=None, now=None, sportsbook_odds=None):
    path = Path(db_path or runtime_path("ARB_DB_PATH", "arb_scanner.db"))
    if not path.is_file():
        raise ValueError("No saved comparisons yet. Run a confirmed scan first.")
    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        conn.execute("PRAGMA query_only=ON")
        row = conn.execute("SELECT payload FROM hedge_comparisons WHERE id=?", (comparison_id,)).fetchone()
        if row is None:
            raise ValueError("Saved comparison not found.")
        payload = json.loads(row[0])
        odds = payload["americanOdds"] if sportsbook_odds is None else sportsbook_odds
        sized = hedge_existing(stake, odds, payload["contractPrice"],
                               payload["availableContracts"], payload["feeMultiplier"])
        return {"comparisonId": comparison_id, "americanOdds": int(odds), "sizing": sized,
                "snapshotExpiresAt": payload["snapshotExpiresAt"],
                "quoteStatus": quote_status(payload, now or datetime.now(timezone.utc)),
                "warning": payload["warning"]}
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read-only saved-snapshot hedge calculator")
    parser.add_argument("--comparison-id", type=int, required=True)
    parser.add_argument("--stake", required=True)
    parser.add_argument("--odds", type=int)
    args = parser.parse_args()
    try:
        print(json.dumps(calculate_saved(args.comparison_id, args.stake, sportsbook_odds=args.odds), allow_nan=False))
    except (ValueError, sqlite3.Error):
        print(json.dumps({"error": "Comparison unavailable or stake invalid. Use a saved comparison and $0.01–$100,000 with at most two decimals."}))
        raise SystemExit(2)
