"""Offline credit guard shared by dashboard projections and paid scan admission."""

import os
from datetime import datetime, timezone

from .arb_alert_bot import _as_utc_datetime


def _setting(name, default, minimum=0):
    raw = os.environ.get(name, str(default)).strip()
    if not raw.isascii() or not raw.isdecimal():
        raise ValueError(f"{name} must be a whole number of at least {minimum}.")
    value = int(raw)
    if not minimum <= value <= 2_147_483_647:
        raise ValueError(f"{name} must be between {minimum} and 2147483647.")
    return value


def credit_status(conn=None, now=None):
    """No SDK calls. Unknown or unaccounted spend cannot establish a reserve."""
    now = now or datetime.now(timezone.utc)
    warning = _setting("ARB_CREDIT_WARNING_THRESHOLD", 100)
    reserve = _setting("ARB_CREDIT_RESERVE", 20)
    estimate = _setting("ARB_SCAN_ESTIMATED_CREDITS", 8, 1)
    max_age = _setting("ARB_CREDIT_MAX_AGE_SECONDS", 86400, 1)
    if warning < reserve:
        raise ValueError("ARB_CREDIT_WARNING_THRESHOLD must be at least ARB_CREDIT_RESERVE.")
    result = dict(
        state="missing", remaining=None, recordedAt=None, ageSeconds=None,
        warningThreshold=warning, reserveThreshold=reserve,
        estimatedScanCredits=estimate, estimatedRemainingAfterScan=None,
        maxAgeSeconds=max_age, blocked=True,
        message="No saved provider credit balance. Dashboard scans are paused; no balance request was made.",
    )
    if conn is None:
        return result
    # Do not silently substitute an older high balance when the latest response
    # omitted quota. A later paid request may have spent an unknown amount.
    row = conn.execute(
        "SELECT ran_at, credits_remaining FROM scan_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return result
    recorded = _as_utc_datetime(row[0])
    remaining = row[1]
    if not isinstance(remaining, int) or remaining < 0:
        return result
    result.update(remaining=remaining, recordedAt=recorded.isoformat() if recorded else None)
    age = (now - recorded).total_seconds() if recorded else None
    result["ageSeconds"] = max(0, int(age)) if age is not None else None
    # A failed/interrupted job can spend AFTER its last saved sport. Its saved
    # partial results cannot establish a post-job balance: require quota newer
    # than its finish, not merely newer than its start. A failed job with no
    # finish timestamp has no provable end to its spending and fails closed.
    # Older readable stores may not yet have the dashboard job ledger.
    has_jobs = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_scan_jobs'"
    ).fetchone()
    unaccounted = has_jobs and conn.execute(
        """SELECT 1 FROM dashboard_scan_jobs
           WHERE started >= ?
              OR (state='failed' AND (finished IS NULL OR finished >= ?))
           LIMIT 1""",
        (recorded.timestamp() if recorded else 0, recorded.timestamp() if recorded else 0),
    ).fetchone()
    if age is None or age < 0 or age >= max_age or unaccounted:
        result.update(
            state="stale",
            message="Saved credit balance is outdated or later spending is unverified. Dashboard scans are paused; no balance request was made.",
        )
        return result
    after = remaining - estimate
    blocked = after < reserve
    low = remaining <= warning or after <= warning
    result.update(
        state="reserve" if blocked else "low" if low else "ok",
        blocked=blocked, estimatedRemainingAfterScan=after,
        message=(
            f"Credit reserve protected: {remaining} saved credits minus an estimated {estimate} "
            f"would leave {after}, below the {reserve}-credit reserve. No scan was started."
            if blocked else
            "Low API credits: this scan may reach the warning threshold."
            if low else "Saved credit balance is above the warning and reserve thresholds."
        ),
    )
    return result
