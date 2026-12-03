"""Additive SQLite tables for owner-reviewed promotion terms."""

PROMOTION_COLUMNS = {
    "promotion_drafts": {
        "id", "owner", "version", "source_text", "payload", "status",
        "created_at", "updated_at",
    },
    "promotion_reviews": {
        "id", "promotion_id", "version", "decision", "payload", "reviewer", "reviewed_at",
    },
    "promotion_calculations": {
        "id", "promotion_id", "version", "inputs", "result", "calculated_at",
    },
    "promotion_extractions": {
        "request_id", "promotion_id", "expected_version", "state", "created_at", "updated_at",
    },
}


def migrate_tables(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS promotion_drafts(
        id TEXT PRIMARY KEY,
        owner TEXT NOT NULL,
        version INTEGER NOT NULL,
        source_text TEXT NOT NULL,
        payload TEXT NOT NULL,
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS promotion_reviews(
        id TEXT PRIMARY KEY,
        promotion_id TEXT NOT NULL REFERENCES promotion_drafts(id),
        version INTEGER NOT NULL,
        decision TEXT NOT NULL,
        payload TEXT NOT NULL,
        reviewer TEXT NOT NULL,
        reviewed_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS promotion_calculations(
        id TEXT PRIMARY KEY,
        promotion_id TEXT NOT NULL REFERENCES promotion_drafts(id),
        version INTEGER NOT NULL,
        inputs TEXT NOT NULL,
        result TEXT NOT NULL,
        calculated_at TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS promotion_extractions(
        request_id TEXT PRIMARY KEY,
        promotion_id TEXT NOT NULL REFERENCES promotion_drafts(id),
        expected_version INTEGER NOT NULL,
        state TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS promotion_reviews_owner ON promotion_reviews(promotion_id,version)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS promotion_calculations_version ON promotion_calculations(promotion_id,version)"
    )
