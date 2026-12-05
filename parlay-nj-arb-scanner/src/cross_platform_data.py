"""Saved comparison projection and calculator. Read-only SQLite, no network."""

import argparse
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .arb_alert_bot import MAX_QUOTE_AGE_SECONDS, _as_utc_datetime, _safe_error, runtime_path
from .hedging import hedge_existing
from .kalshi import SERIES, SNAPSHOT_SECONDS, MAX_ORDERBOOKS, strict_time
from .ladder_math import add_fee_provenance, hedge_ladder, validate_fee
from .fee_spec_review import fee_spec_status
from .settlement_review import project_review
from .store import connect_store

MAX_COMPARISON_BYTES = 8 * 1024 * 1024


def quote_status(payload, now):
    start = strict_time(payload.get("startTime"))
    deadline = strict_time(payload.get("snapshotExpiresAt"))
    if (start and start <= now) or (deadline and deadline <= now):
        return "stale"
    received = strict_time(payload.get("observedAt"))
    if not start or not deadline or not received or received > now or deadline <= received or deadline > received + timedelta(seconds=SNAPSHOT_SECONDS):
        return "unknown"
    quote = strict_time(payload.get("sportsbookQuoteTime"))
    if not quote or payload["sportsbookFreshness"] != "fresh":
        return "unknown"
    age = (now - quote).total_seconds()
    if age > MAX_QUOTE_AGE_SECONDS:
        return "stale"
    # REST receipt time isn't the exchange's last price update.
    return "snapshot" if age >= -30 else "unknown"


def read_cross_platform(conn=None, now=None):
    now = now or datetime.now(timezone.utc)
    fee_status = fee_spec_status(now)
    result = {
        "kalshi": {
            "supportedSports": list(SERIES), "snapshotSeconds": SNAPSHOT_SECONDS,
            "maxOrderbooksPerSport": MAX_ORDERBOOKS, "requiresTradingKey": False,
            "status": "not_scanned", "lastScanAt": None,
            "message": "No Kalshi comparisons saved yet. The next explicitly requested scan checks NBA/NHL game-winner markets. No trading key is needed.",
            "runs": [],
            "comparisonsTotal": 0, "comparisonsShown": 0, "comparisonLimitReached": False,
            **fee_status,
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
    result["kalshi"]["comparisonsTotal"] = conn.execute("SELECT COUNT(*) FROM hedge_comparisons").fetchone()[0]
    evidence_bytes = 2
    for row in conn.execute("SELECT * FROM hedge_comparisons ORDER BY observed_at DESC,id DESC LIMIT 500"):
        payload = json.loads(row["payload"])
        projected = {
            **payload, "id": row["id"], "fingerprint": row["fingerprint"],
            "quoteStatus": quote_status(payload, now),
            "coverageWarning": payload.get("coverageWarning", "Legacy capture: scan coverage not retained."),
            **project_review(conn, row["id"], payload),
        }
        projected["sizing"] = add_fee_provenance(dict(payload.get("sizing") or {}), now)
        if fee_status["feeSpecWarning"]:
            projected["warning"] = (projected.get("warning", "") + " " + fee_status["feeSpecWarning"]).strip()
        # Bound the serialized representation actually sent on stdout, including
        # default JSON Unicode escaping. Never let valid stored evidence turn the
        # whole dashboard into a maxBuffer failure.
        size = len(json.dumps(projected, allow_nan=False).encode("utf-8")) + 2
        if evidence_bytes + size > MAX_COMPARISON_BYTES:
            continue
        result["comparisons"].append(projected)
        evidence_bytes += size
    shown = len(result["comparisons"])
    total = result["kalshi"]["comparisonsTotal"]
    result["kalshi"].update(comparisonsShown=shown, comparisonLimitReached=shown < total)
    if shown < total:
        result["kalshi"]["message"] += (
            f" Dashboard evidence is bounded: showing {shown} of {total} saved comparisons. "
            "Use Sheet View with a selected event to inspect other saved evidence.")
    return result


def calculate_saved(comparison_id, stake, db_path=None, now=None, sportsbook_odds=None, requested_contracts=None):
    path = Path(db_path or runtime_path("ARB_DB_PATH", "arb_scanner.db"))
    if not path.is_file():
        raise ValueError("No saved comparisons yet. Run a confirmed scan first.")
    conn = connect_store(path, readonly=True)
    try:
        conn.execute("PRAGMA query_only=ON")
        row = conn.execute("SELECT payload FROM hedge_comparisons WHERE id=?", (comparison_id,)).fetchone()
        if row is None:
            raise ValueError("Saved comparison not found.")
        payload = json.loads(row[0])
        validate_fee(payload["feeType"], payload["feeMultiplier"])
        odds = payload["americanOdds"] if sportsbook_odds is None else sportsbook_odds
        if payload.get("ladder"):
            sized = hedge_ladder(stake, odds, payload["ladder"], payload["feeMultiplier"],
                                 payload["feeType"], requested_contracts)
        else:
            if requested_contracts is not None:
                raise ValueError("Legacy single-level records do not support requested-contract edits.")
            sized = hedge_existing(stake, odds, payload["contractPrice"],
                                   payload["availableContracts"], payload["feeMultiplier"])
        sized = add_fee_provenance(sized, now or datetime.now(timezone.utc))
        return {"comparisonId": comparison_id, "americanOdds": int(odds), "sizing": sized,
                **project_review(conn, comparison_id, payload, sized),
                "coverageWarning": payload.get("coverageWarning", "Legacy capture: scan coverage not retained."),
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
    parser.add_argument("--contracts", type=int)
    args = parser.parse_args()
    try:
        print(json.dumps(calculate_saved(args.comparison_id, args.stake, sportsbook_odds=args.odds,
                                        requested_contracts=args.contracts), allow_nan=False))
    except (ValueError, sqlite3.Error):
        print(json.dumps({"error": "Comparison unavailable or stake invalid. Use a saved comparison and $0.01–$100,000 with at most two decimals."}))
        raise SystemExit(2)
