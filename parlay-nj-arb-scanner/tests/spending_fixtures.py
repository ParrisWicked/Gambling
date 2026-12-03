"""Offline fixtures for the shared spending ledger."""

import time

from src.spending_status import month


def reconcile_usage(conn, observed=None, remaining=None, requests=0, credits=0):
    """Insert an operator checkpoint directly (tests only). Without a remaining
    balance it unlocks monthly counters but is not credit-balance evidence."""
    observed = time.time() - 100 if observed is None else observed
    conn.execute(
        """INSERT INTO spend_reconciliations(provider,recorded,observed,month,requests,credits,
           tokens,remaining,evidence,legacy_scan_id)
           VALUES ('parlay',?,?,?,?,?,0,?,'offline test fixture',0)""",
        (observed, observed, month(observed), requests, credits, remaining),
    )
    conn.commit()
