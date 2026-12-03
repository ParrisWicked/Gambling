"""Choose quota evidence without guessing past missing or uncertain spending."""

from .arb_alert_bot import _as_utc_datetime
from .spending_status import checkpoint, has_schema


def quota_evidence(conn, ignore_scan=None):
    """Return remaining, recorded datetime and whether later spend is uncertain."""
    legacy = conn.execute("SELECT id,ran_at,credits_remaining FROM scan_runs ORDER BY id DESC LIMIT 1").fetchone()
    candidates = []
    cp = checkpoint(conn, "parlay") if has_schema(conn) else None
    if legacy and (not cp or legacy[0] > cp["legacy_scan_id"]):
        parsed = _as_utc_datetime(legacy[1])
        if parsed is None:
            return legacy[2], None, True
        candidates.append((parsed.timestamp(), legacy[2]))
    if cp:
        candidates.append((cp["observed"], cp["remaining"]))
    if has_schema(conn):
        row = conn.execute("""SELECT finished,remaining FROM spend_requests WHERE provider='parlay'
            AND state='succeeded' ORDER BY finished DESC LIMIT 1""").fetchone()
        if row:
            candidates.append(tuple(row))
    if not candidates:
        return None, None, False
    timestamp, remaining = max(candidates, key=lambda r: r[0])
    recorded = _as_utc_datetime(timestamp)
    unknown = False
    if has_schema(conn):
        boundary = cp["recorded"] if cp and cp["observed"] >= timestamp else timestamp
        unknown = bool(conn.execute("""SELECT 1 FROM spend_requests WHERE provider='parlay'
            AND created>=? AND state IN ('in_flight','uncertain') LIMIT 1""", (boundary,)).fetchone())
        unknown = unknown or bool(conn.execute("""SELECT 1 FROM spend_scans WHERE id!=?
            AND (started>=? OR (state='failed' AND (finished IS NULL OR finished>=?)))
            LIMIT 1""", (ignore_scan or "", timestamp, timestamp)).fetchone())
    has_jobs = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_scan_jobs'").fetchone()
    if has_jobs:
        unknown = unknown or bool(conn.execute("""SELECT 1 FROM dashboard_scan_jobs WHERE id!=?
            AND (started>=? OR (state='failed' AND (finished IS NULL OR finished>=?))) LIMIT 1""",
            (ignore_scan or "", timestamp, timestamp)).fetchone())
    return remaining, recorded, unknown
