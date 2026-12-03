"""Additive actual-money journal. No scan/provider dependencies."""

LEDGER_COLUMNS = {
    "ledger_accounts": {"id", "payload"},
    "ledger_account_changes": {"id", "account_id", "payload"},
    "ledger_entries": {"id", "account_id", "external_ref", "payload"},
    "ledger_reviews": {"id", "entry_id", "payload"},
    "ledger_receipts": {"key", "request_hash", "payload"},
    "ledger_drafts": {"id", "version", "payload"},
    "ledger_imports": {"id", "payload"},
    "ledger_import_posts": {"id", "payload"},
}


def migrate_ledger(conn):
    statements = [
        "CREATE TABLE IF NOT EXISTS ledger_accounts(id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
        """CREATE TABLE IF NOT EXISTS ledger_account_changes(
            id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL
            REFERENCES ledger_accounts(id), payload TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS ledger_entries(
            id TEXT PRIMARY KEY, account_id TEXT NOT NULL REFERENCES ledger_accounts(id),
            external_ref TEXT, payload TEXT NOT NULL, UNIQUE(account_id,external_ref))""",
        """CREATE TABLE IF NOT EXISTS ledger_reviews(
            id INTEGER PRIMARY KEY AUTOINCREMENT, entry_id TEXT NOT NULL
            REFERENCES ledger_entries(id), payload TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS ledger_receipts(
            key TEXT PRIMARY KEY, request_hash TEXT NOT NULL, payload TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS ledger_drafts(
            id TEXT PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL)""",
        "CREATE TABLE IF NOT EXISTS ledger_imports(id TEXT PRIMARY KEY, payload TEXT NOT NULL)",
        """CREATE TABLE IF NOT EXISTS ledger_import_posts(
            id TEXT PRIMARY KEY REFERENCES ledger_imports(id), payload TEXT NOT NULL)""",
    ]
    for sql in statements:
        conn.execute(sql)
    # SQLite itself rejects silent rewriting, including accidental future callers.
    for table in LEDGER_COLUMNS:
        if table == "ledger_drafts":
            continue
        for action in ("UPDATE", "DELETE"):
            conn.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()}
                BEFORE {action} ON {table} BEGIN
                SELECT RAISE(ABORT, 'Financial history is append-only'); END""")
