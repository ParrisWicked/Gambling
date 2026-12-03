"""Choose quota evidence without guessing past missing or uncertain spending."""

from .arb_alert_bot import _as_utc_datetime
from .spending_status import checkpoint, has_schema


def _legacy_row(conn, cp, ledger):
    """Newest scan_runs row not written inside a guarded scan. Guarded scans
    report their balance through the request ledger; their per-sport rows (for
    example a sport blocked before any request) are not balance evidence."""
    windows = conn.execute(
        "SELECT started, COALESCE(finished, 1e18) FROM spend_scans"
    ).fetchall() if ledger else []
    floor = cp["legacy_scan_id"] if cp else 0
    for row_id, ran_at, remaining in conn.execute(
        "SELECT id,ran_at,credits_remaining FROM scan_runs WHERE id>? ORDER BY id DESC LIMIT 200", (floor,)
    ):
        parsed = _as_utc_datetime(ran_at)
        if parsed is None:
            return remaining, None
        if not any(start <= parsed.timestamp() <= end for start, end in windows):
            return remaining, parsed.timestamp()
    return None


def quota_evidence(conn, ignore_scan=None):
    """Return (remaining, recorded datetime, later spending unverified)."""
    ledger = has_schema(conn)
    cp = checkpoint(conn, "parlay") if ledger else None
    candidates = []
    legacy = _legacy_row(conn, cp, ledger)
    if legacy and legacy[1] is None:
        return legacy[0], None, True
    if legacy:
        candidates.append((legacy[1], legacy[0]))
    if cp and cp["remaining"] is not None:  # A usage-only checkpoint is not balance evidence.
        candidates.append((cp["observed"], cp["remaining"]))
    if ledger:
        row = conn.execute("""SELECT finished,remaining FROM spend_requests WHERE provider='parlay'
            AND state='succeeded' ORDER BY finished DESC LIMIT 1""").fetchone()
        if row:
            candidates.append(tuple(row))
    if not candidates:
        return None, None, False
    timestamp, remaining = max(candidates, key=lambda r: r[0])
    recorded = _as_utc_datetime(timestamp)
    unknown = False
    if ledger:
        # A checkpoint covers everything that happened before it was recorded.
        boundary = cp["recorded"] if cp and cp["observed"] >= timestamp else timestamp
        unknown = bool(conn.execute("""SELECT 1 FROM spend_requests WHERE provider='parlay'
            AND (created>=? OR finished>=?) AND state IN ('in_flight','uncertain','failed') LIMIT 1""",
            (boundary, boundary)).fetchone())
        unknown = unknown or bool(conn.execute("""SELECT 1 FROM spend_scans WHERE id!=? AND started>=?
            AND state IN ('queued','running') LIMIT 1""", (ignore_scan or "", boundary)).fetchone())
    has_jobs = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_scan_jobs'").fetchone()
    if has_jobs:
        # Ledger-tracked dashboard jobs are judged by their request records.
        tracked = "AND id NOT IN (SELECT id FROM spend_scans)" if ledger else ""
        boundary = cp["recorded"] if cp and cp["observed"] >= timestamp else timestamp
        unknown = unknown or bool(conn.execute(f"""SELECT 1 FROM dashboard_scan_jobs WHERE id!=? {tracked}
            AND (started>=? OR (state='failed' AND (finished IS NULL OR finished>=?))) LIMIT 1""",
            (ignore_scan or "", boundary, boundary)).fetchone())
    return remaining, recorded, unknown
