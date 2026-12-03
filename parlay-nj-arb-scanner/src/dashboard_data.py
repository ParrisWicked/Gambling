"""Read-only dashboard projection of the scanner's existing SQLite store.

This command never requests odds, sends alerts, or creates/migrates a database.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .arb_alert_bot import (
    SPORTS, NJ_BOOKS, TOTAL_STAKE, ROUND_STAKE_TO_NEAREST, MIN_ROI_PCT,
    MAX_QUOTE_AGE_SECONDS, DEDUP_WINDOW_MINUTES, SCHEMA_VERSION,
    _as_utc_datetime, _safe_error, runtime_path,
)
from .cross_platform_data import read_cross_platform
from .store import connect_store
from .credit_policy import credit_status


def read_dashboard(db_path: str | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    path = Path(db_path or runtime_path("ARB_DB_PATH", "arb_scanner.db"))
    result = {
        "generatedAt": now.isoformat(),
        "hasDatabase": path.is_file(),
        "credits": credit_status(now=now),
        "scans": [],
        "opportunities": [],
        "summary": {
            "totalScans": 0, "eventsObserved": 0, "opportunitiesDetected": 0,
            "alertsSent": 0, "errors": 0, "creditsUsed": None,
            "creditsRemaining": None, "lastScanAt": None,
        },
        "settings": {
            "sports": SPORTS, "books": NJ_BOOKS, "targetStake": TOTAL_STAKE,
            "roundingStep": ROUND_STAKE_TO_NEAREST, "minRoiPct": MIN_ROI_PCT,
            "maxQuoteAgeSeconds": MAX_QUOTE_AGE_SECONDS,
            "dedupMinutes": DEDUP_WINDOW_MINUTES,
            "apiConfigured": bool(os.environ.get("PARLAY_API_KEY", "").strip()),
            "discordConfigured": bool(os.environ.get("DISCORD_WEBHOOK_URL", "").strip()),
            "observationOnly": True,
            "scanCommand": "cd parlay-nj-arb-scanner && python src/arb_alert_bot.py --once --no-alerts",
        },
        **read_cross_platform(now=now),
    }
    if not result["hasDatabase"]:
        return result
    conn = connect_store(path, readonly=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only = ON")
        version = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        if version is None or not 2 <= int(version[0]) <= SCHEMA_VERSION:
            raise RuntimeError("Run python -m src.store_backup migrate offline to migrate the saved database without spending credits.")
        result["credits"] = credit_status(conn, now)
        totals = conn.execute(
            """SELECT COUNT(*) AS runs, COALESCE(SUM(events_found),0) AS events,
               COALESCE(SUM(arbs_detected),0) AS arbs,
               COALESCE(SUM(new_alerts_sent),0) AS alerts,
               COALESCE(SUM(CASE WHEN status != 'ok' THEN 1 ELSE 0 END),0) AS errors
               FROM scan_runs"""
        ).fetchone()
        rows = conn.execute("SELECT * FROM scan_runs ORDER BY id DESC LIMIT 200").fetchall()
        result["scans"] = [{
            "id": row["id"], "ranAt": row["ran_at"], "sport": row["sport"],
            "status": row["status"], "eventsFound": row["events_found"],
            "arbsDetected": row["arbs_detected"], "alertsSent": row["new_alerts_sent"],
            "creditsUsed": row["credits_used"], "creditsRemaining": row["credits_remaining"],
            "errorMessage": _safe_error(row["error_message"]) if row["error_message"] else None,
        } for row in rows]
        result["summary"].update({
            "totalScans": totals["runs"], "eventsObserved": totals["events"],
            "opportunitiesDetected": totals["arbs"], "alertsSent": totals["alerts"],
            "errors": totals["errors"],
        })
        if rows:
            result["summary"].update({
                "lastScanAt": rows[0]["ran_at"],
                "creditsUsed": rows[0]["credits_used"],
                "creditsRemaining": rows[0]["credits_remaining"],
            })
        for row in conn.execute(
            "SELECT * FROM observations ORDER BY observed_at DESC, id DESC LIMIT 500"
        ):
            arb = json.loads(row["payload"])
            deadline = _as_utc_datetime(arb.get("fresh_until"))
            start = _as_utc_datetime(row["start_time"])
            status = "unknown"
            if arb["freshness"] == "fresh":
                status = "fresh" if deadline and deadline > now else "stale"
            if start and start <= now:
                status = "stale"
            result["opportunities"].append({
                "id": row["id"], "fingerprint": row["fingerprint"],
                "eventId": arb.get("event_id") or "legacy:" + row["fingerprint"],
                "sport": row["sport"], "matchup": row["matchup"],
                "marketLabel": row["market_label"], "startTime": row["start_time"],
                "observedAt": row["observed_at"], "freshness": arb["freshness"],
                "quoteStatus": status, "roiPct": arb["roi_pct"],
                "realProfit": arb["real_profit"],
                "targetStake": arb.get("target_stake", TOTAL_STAKE),
                "totalOutlay": arb["total_rounded_stake"],
                "netIfAWins": arb["net_if_a_wins"], "netIfBWins": arb["net_if_b_wins"],
                "legA": _leg(arb, "a"), "legB": _leg(arb, "b"),
            })
        result.update(read_cross_platform(conn, now))
        return result
    finally:
        conn.close()


def _leg(arb: dict, suffix: str) -> dict:
    return {
        "book": arb[f"book_{suffix}"], "side": arb[f"side_{suffix}"],
        "price": arb[f"price_{suffix}"], "point": arb.get(f"point_{suffix}"),
        "stake": arb[f"stake_{suffix}"],
    }


if __name__ == "__main__":
    print(json.dumps(read_dashboard(), allow_nan=False))
