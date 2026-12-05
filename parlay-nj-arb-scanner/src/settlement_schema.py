"""Additive, append-only settlement review history migration."""

import json


REVIEW_HISTORY_COLUMNS = {
    "settlement_review_revisions": {
        "id", "comparison_id", "event", "evidence_version", "recorded_at",
        "reviewer", "payload", "reason", "invalidated_by_evidence_version",
    },
}


def migrate_review_history(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS settlement_review_revisions(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            comparison_id INTEGER NOT NULL REFERENCES hedge_comparisons(id),
            event TEXT NOT NULL CHECK(event IN (
                'legacy_snapshot', 'saved', 'approval_invalidated'
            )),
            evidence_version TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            reviewer TEXT NOT NULL,
            payload TEXT NOT NULL,
            reason TEXT,
            invalidated_by_evidence_version TEXT
        )
    """)
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS settlement_review_revisions_no_update
        BEFORE UPDATE ON settlement_review_revisions
        BEGIN
            SELECT RAISE(ABORT, 'settlement review history is append-only');
        END
    """)
    conn.execute("""
        CREATE TRIGGER IF NOT EXISTS settlement_review_revisions_no_delete
        BEFORE DELETE ON settlement_review_revisions
        BEGIN
            SELECT RAISE(ABORT, 'settlement review history is append-only');
        END
    """)

    # Preserve the latest review from earlier schemas as its first audit entry.
    # A malformed saved row must stop the migration rather than discard evidence.
    for comparison_id, raw in conn.execute(
        """SELECT current.comparison_id,current.payload FROM settlement_reviews current
           WHERE NOT EXISTS (
               SELECT 1 FROM settlement_review_revisions history
               WHERE history.comparison_id=current.comparison_id
           )"""
    ).fetchall():
        review = json.loads(raw)
        conn.execute(
            """INSERT INTO settlement_review_revisions(
                   comparison_id,event,evidence_version,recorded_at,reviewer,payload
               ) VALUES(?,?,?,?,?,?)""",
            (
                comparison_id,
                "legacy_snapshot",
                review["evidenceVersion"],
                review["reviewedAt"],
                review["reviewer"],
                raw,
            ),
        )
