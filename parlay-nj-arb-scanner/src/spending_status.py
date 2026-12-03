"""Pure projections/settings shared by all spending entry points."""

import json
import time
from datetime import datetime, timezone

from .credit_policy import _setting
from .store import recovery_hold

ACTIVE = ("queued", "running")
PROVIDERS = ("parlay", "gemini")


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat() if timestamp else None


def month(now):
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m")


def birth(pid):
    from pathlib import Path
    try:
        stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return None if stat[0] == "Z" else stat[19]
    except (OSError, IndexError, TypeError):
        return None


def settings():
    return {
        "cooldown": _setting("ARB_SCAN_COOLDOWN_SECONDS", 900, 1),
        "daily": _setting("ARB_SCAN_DAILY_LIMIT", 3, 1),
        "per_request": _setting("ARB_PARLAY_CREDITS_PER_REQUEST", 2, 1),
        "scan_credits": _setting("ARB_SCAN_ESTIMATED_CREDITS", 8, 1),
        "parlay": {
            "requests": _setting("ARB_PARLAY_MONTHLY_REQUEST_LIMIT", 120),
            "credits": _setting("ARB_PARLAY_MONTHLY_CREDIT_LIMIT", 240), "tokens": 0,
        },
        "gemini": {
            "requests": _setting("ARB_GEMINI_MONTHLY_REQUEST_LIMIT", 0),
            # Gemini's existing generic "credits" ledger column stores owner-
            # configured estimated micro-USD, not Replit's actual credit bill.
            "credits": _setting("ARB_GEMINI_MONTHLY_ESTIMATED_COST_MICROS", 0),
            "tokens": _setting("ARB_GEMINI_MONTHLY_TOKEN_LIMIT", 0),
            "estimated_cost_per_call_micros": _setting("ARB_GEMINI_ESTIMATED_COST_MICROS_PER_CALL", 0),
        },
    }


def has_schema(conn):
    return conn is not None and bool(conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='spend_reconciliations'"
    ).fetchone())


def restore_time(conn):
    row = conn.execute("SELECT value FROM schema_meta WHERE key='last_restore'").fetchone()
    if not row:
        return 0
    try:
        value = datetime.fromisoformat(json.loads(row[0])["restoredAt"]).timestamp()
        if not 0 < value < float("inf"):
            raise ValueError
        return value
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("Recovery metadata is invalid; spending is locked.") from None


def checkpoint(conn, provider):
    row = conn.execute("SELECT * FROM spend_reconciliations WHERE provider=? ORDER BY id DESC LIMIT 1", (provider,)).fetchone()
    if not row:
        return None
    keys = [r[1] for r in conn.execute("PRAGMA table_info(spend_reconciliations)")]
    return dict(zip(keys, row))


def provider_status(conn, provider, now, config=None):
    config = config or settings()
    limits = config[provider]
    enabled = (
        limits["requests"] > 0 and limits["credits"] > 0
        and (provider == "parlay" or (
            limits["tokens"] > 0 and limits["estimated_cost_per_call_micros"] > 0
        ))
    )
    result = dict(provider=provider, enabled=enabled, month=month(now),
                  state="reconcile" if enabled else "disabled", blocked=True,
                  message="Verify current provider records and reconcile this UTC month before spending." if enabled else
                          ("Gemini spending is disabled until monthly request/token/cost limits and a per-call cost estimate are configured."
                           if provider == "gemini" else
                           "Provider spending is disabled by its monthly limits."),
                  reconciledAt=None)
    for unit in ("requests", "credits", "tokens"):
        result[unit + "Limit"] = limits[unit]
        result[unit + "Used"] = 0
        result[unit + "Reserved"] = 0
    if provider == "gemini":
        result["estimatedCostPerCallMicros"] = limits["estimated_cost_per_call_micros"]
        result["estimatedCostLimitMicros"] = limits["credits"]
        result["estimatedCostUsedMicros"] = 0
        result["estimatedCostReservedMicros"] = 0
    if not has_schema(conn):
        return result
    cp = checkpoint(conn, provider)
    start = datetime.fromtimestamp(now, timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0).timestamp()
    since = max(start, cp["recorded"] if cp and cp["month"] == month(now) else start)
    counts = conn.execute("""SELECT COUNT(*),COALESCE(SUM(COALESCE(actual_credits,credits)),0),
        COALESCE(SUM(COALESCE(actual_tokens,tokens)),0) FROM spend_requests
        WHERE provider=? AND created>=?""", (provider, since)).fetchone()
    reserved = (0, 0, 0)
    if provider == "gemini":
        reserved = conn.execute("""SELECT COUNT(*),COALESCE(SUM(credits),0),COALESCE(SUM(tokens),0)
            FROM spend_requests WHERE provider=? AND created>=? AND state='in_flight'""",
            (provider, since)).fetchone()
    for unit, value, active in zip(("requests", "credits", "tokens"), counts, reserved):
        result[unit + "Used"] = value - active + (cp[unit] if cp and cp["month"] == month(now) else 0)
        result[unit + "Reserved"] = active
    if provider == "parlay":
        for scan in conn.execute("SELECT id,requests_reserved,credits_reserved FROM spend_scans WHERE state IN ('queued','running')"):
            used = conn.execute("""SELECT COUNT(*),COALESCE(SUM(COALESCE(actual_credits,credits)),0)
                FROM spend_requests WHERE scan_id=?""", (scan[0],)).fetchone()
            result["requestsReserved"] += max(0, scan[1] - used[0])
            result["creditsReserved"] += max(0, scan[2] - used[1])
    if provider == "gemini":
        result["estimatedCostUsedMicros"] = result["creditsUsed"]
        result["estimatedCostReservedMicros"] = result["creditsReserved"]
    if not enabled:
        return result
    if not cp or cp["month"] != month(now) or cp["observed"] <= restore_time(conn):
        return result
    result["reconciledAt"] = iso(cp["observed"])
    states = "('in_flight','uncertain','failed')" if provider == "gemini" else "('in_flight','uncertain')"
    unresolved = conn.execute(
        f"""SELECT 1 FROM spend_requests WHERE provider=? AND created>=?
            AND state IN {states} LIMIT 1""", (provider, cp["recorded"])
    ).fetchone()
    if unresolved:
        result.update(state="uncertain", message="A provider request is active or its final spending is uncertain. Reconcile after it has ended.")
        return result
    for unit in ("requests", "credits", "tokens"):
        if limits[unit] and result[unit + "Used"] + result[unit + "Reserved"] > limits[unit]:
            result.update(state="limit", message=f"The {provider} monthly {unit} allowance has been exceeded.")
            return result
    result.update(state="ready", blocked=False, message="Locally recorded monthly allowances are available; this is not a provider invoice cap.")
    return result


def budget_status(conn=None, now=None):
    now = time.time() if now is None else now
    config = settings()
    providers = [provider_status(conn, p, now, config) for p in PROVIDERS]
    result = dict(blocked=True, message="Spending schema is unavailable. Migrate offline; do not initialize a replacement store.",
                  cooldownSeconds=config["cooldown"], dailyLimit=config["daily"], scansRemaining=0,
                  nextAllowedAt=None, recoveryHoldUntil=None, providers=providers)
    if not has_schema(conn):
        return result
    # Old dashboard attempts remain part of the same limits after migration.
    scans = conn.execute("""SELECT id,started FROM spend_scans UNION
        SELECT id,started FROM dashboard_scan_jobs WHERE id NOT IN (SELECT id FROM spend_scans)
        ORDER BY started DESC""").fetchall()
    recent = [r for r in scans if r[1] > now - 86400]
    hold = recovery_hold(conn)
    next_at = max(hold, scans[0][1] + config["cooldown"] if scans else 0,
                  recent[config["daily"] - 1][1] + 86400 if len(recent) >= config["daily"] else 0)
    result.update(scansRemaining=max(0, config["daily"] - len(recent)),
                  nextAllowedAt=iso(next_at) if next_at > now else None,
                  recoveryHoldUntil=iso(hold) if hold > now else None)
    active = conn.execute("SELECT 1 FROM spend_scans WHERE state IN ('queued','running') LIMIT 1").fetchone()
    parlay = providers[0]
    if next_at > now:
        result["message"] = "Recovery hold or shared cooldown/rolling-day scan limit is active."
    elif active:
        result["message"] = "A shared scan reservation is active; another scan cannot start."
    elif parlay["blocked"]:
        result["message"] = parlay["message"]
    else:
        result.update(blocked=False, message="Shared scan admission is available; saved quota and per-request allowances are rechecked before spending.")
    return result
