"""Additive schema only: importing this module never contacts a provider."""

BUDGET_COLUMNS = {
    "spend_scans": {"id", "source", "started", "finished", "state", "pid", "birth",
                    "requests_reserved", "credits_reserved", "handoff_hash", "handoff_until"},
    "spend_requests": {"id", "scan_id", "provider", "created", "finished", "state",
                       "credits", "tokens", "actual_credits", "actual_tokens", "remaining", "balance_before"},
    "spend_reconciliations": {"id", "provider", "recorded", "observed", "month", "requests",
                              "credits", "tokens", "remaining", "evidence", "legacy_scan_id"},
}


def migrate_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS spend_scans(
        id TEXT PRIMARY KEY, source TEXT NOT NULL, started REAL NOT NULL,
        finished REAL, state TEXT NOT NULL, pid INTEGER, birth TEXT,
        requests_reserved INTEGER NOT NULL, credits_reserved INTEGER NOT NULL,
        handoff_hash TEXT, handoff_until REAL)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS spend_requests(
        id TEXT PRIMARY KEY, scan_id TEXT, provider TEXT NOT NULL,
        created REAL NOT NULL, finished REAL, state TEXT NOT NULL,
        credits INTEGER NOT NULL, tokens INTEGER NOT NULL,
        actual_credits INTEGER, actual_tokens INTEGER, remaining INTEGER,
        balance_before INTEGER)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS spend_reconciliations(
        id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL,
        recorded REAL NOT NULL, observed REAL NOT NULL, month TEXT NOT NULL,
        requests INTEGER NOT NULL, credits INTEGER NOT NULL, tokens INTEGER NOT NULL,
        remaining INTEGER, evidence TEXT NOT NULL, legacy_scan_id INTEGER NOT NULL)""")
    conn.execute("CREATE INDEX IF NOT EXISTS spend_requests_provider_created ON spend_requests(provider,created)")
