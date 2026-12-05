"""Versioned human settlement assumptions, separate from payout arithmetic."""
import argparse
import hashlib
import json
from datetime import datetime, timezone
from urllib.parse import urlparse

from .kalshi import number

FIELDS = ("sportsbookTermsUrl", "sportsbookTerms", "eventOutcomes", "overtime",
          "draw", "push", "void", "cancellation", "postponement")
COMPLETION = ("Owner must approve rule equivalence and manually verify executable prices, "
              "balances on both platforms, limits, current fees and actual fills. "
              "No order is placed. No unconditional profit guarantee.")


def evidence_version(payload):
    keys = ("eventId", "sport", "matchup", "startTime", "sportsbook", "sportsbookTeam",
            "ticker", "contractSide", "contractQuestion", "yesTeam", "rulesPrimary",
            "rulesSecondary", "contractTermsUrl")
    return hashlib.sha256(json.dumps({k: payload.get(k) for k in keys},
                                    sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_review(conn, comparison_id, payload):
    table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settlement_reviews'").fetchone()
    if not table:
        return None
    row = conn.execute("SELECT payload FROM settlement_reviews WHERE comparison_id=?", (comparison_id,)).fetchone()
    if not row:
        return None
    review = json.loads(row[0])
    if review["evidenceVersion"] != evidence_version(payload):
        review.update(approved=False, status="candidate")
    return review


def list_review_history(conn, comparison_id, current_payload=None):
    """Read immutable review snapshots; flag approvals no longer valid for current evidence."""
    comparison = conn.execute(
        "SELECT payload FROM hedge_comparisons WHERE id=?", (comparison_id,)
    ).fetchone()
    if not comparison:
        raise ValueError("Comparison not found.")
    current_payload = current_payload or json.loads(comparison[0])
    current_version = evidence_version(current_payload)
    table = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='settlement_review_revisions'"
    ).fetchone()
    if not table:
        # Read-only compatibility for a store not yet opened by the additive migration.
        review = read_review(conn, comparison_id, current_payload)
        if not review:
            return []
        return [{
            "id": 0, "event": "legacy_snapshot", "evidenceVersion": review["evidenceVersion"],
            "recordedAt": review["reviewedAt"], "reviewer": review["reviewer"],
            "review": review,
        }]
    rows = conn.execute(
        """SELECT id,event,evidence_version,recorded_at,reviewer,payload,reason,
                  invalidated_by_evidence_version
           FROM settlement_review_revisions
           WHERE comparison_id=? ORDER BY id""",
        (comparison_id,),
    ).fetchall()
    history = []
    for row in rows:
        item = {
            "id": row[0], "event": row[1], "evidenceVersion": row[2],
            "recordedAt": row[3], "reviewer": row[4], "review": json.loads(row[5]),
        }
        if row[6] is not None:
            item["reason"] = row[6]
        if row[7] is not None:
            item["invalidatedByEvidenceVersion"] = row[7]
        elif item["review"].get("approved") and row[2] != current_version:
            # A new source capture can invalidate approval before an owner next saves.
            # Surface it on read without mutating the audit trail.
            item["reason"] = "source_evidence_changed"
            item["invalidatedByEvidenceVersion"] = current_version
        history.append(item)
    return history


def risk_audit(sizing):
    stake = number(sizing["sportsbookStake"])
    cost, fee = number(sizing["contractCost"]), number(sizing["feeEstimate"])
    return [
        {"scenario": "Sportsbook push/void, exchange loses", "net": float(-cost-fee),
         "assumption": "Sportsbook stake returned; exchange pays zero. Credible cancellation/draw rule mismatch stress."},
        {"scenario": "Sportsbook loses, exchange cost refunded", "net": float(-stake-fee),
         "assumption": "Exchange returns purchase cost only; trading fees retained. Not a claim of the exchange rule."},
        {"scenario": "Both stakes/cost refunded", "net": float(-fee),
         "assumption": "Trading fees retained; a refund is not profitable."},
        {"scenario": "Sportsbook void, exchange fair-price settlement at zero", "net": float(-cost-fee),
         "assumption": "Conservative lower bound for discretionary fair-price settlement; review exact terms."},
    ]


def project_review(conn, comparison_id, payload, sizing=None):
    review = read_review(conn, comparison_id, payload)
    state = review["status"] if review else "candidate"
    sized = sizing or payload["sizing"]
    if state != "incompatible" and sized["minProfit"] <= 0:
        state = "hedge_only"
    return {"evidenceVersion": evidence_version(payload),
            **({"review": review} if review else {}),
            "settlementStatus": review["status"] if review and review["status"] in
                ("owner_rules_reviewed", "incompatible") else "review_required",
            "researchState": state, "riskAudit": risk_audit(sized)}


def save_review(path, data, reviewer, now=None):
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Verified reviewer required.")
    from .arb_alert_bot import init_db
    # Explicit owner writes may apply additive schema migrations, never initialize
    # a missing store. GETs/calculators remain strictly read-only.
    conn = init_db(path, allow_create=False)
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT payload FROM hedge_comparisons WHERE id=?", (data["comparisonId"],)).fetchone()
        if not row:
            raise ValueError("Comparison not found.")
        payload = json.loads(row[0])
        version = evidence_version(payload)
        if data.get("evidenceVersion") != version:
            raise ValueError("Source evidence changed; reload and review it again.")
        evidence = data.get("evidence")
        if not isinstance(evidence, dict) or set(evidence) != set(FIELDS):
            raise ValueError("All settlement checklist fields are required.")
        if any(not isinstance(v, str) or not v.strip() or len(v) > 6000 for v in evidence.values()):
            raise ValueError("Supply source evidence and a rule comparison for every field.")
        if len(json.dumps(evidence, ensure_ascii=False)) > 24000:
            raise ValueError("Keep combined evidence below 24,000 characters for spreadsheet portability.")
        url = urlparse(evidence["sportsbookTermsUrl"])
        if url.scheme != "https" or not url.hostname:
            raise ValueError("An HTTPS sportsbook terms source is required.")
        if type(data.get("approve")) is not bool or type(data.get("compatible")) is not bool:
            raise ValueError("Explicit compatibility and approval required.")
        previous = read_review(conn, data["comparisonId"], payload)
        changed = previous and (previous["evidence"] != evidence or previous["compatible"] != data["compatible"]
                                or previous["evidenceVersion"] != version)
        current_row = conn.execute(
            "SELECT payload FROM settlement_reviews WHERE comparison_id=?",
            (data["comparisonId"],),
        ).fetchone()
        current_review = json.loads(current_row[0]) if current_row else None
        reviewed_at = (now or datetime.now(timezone.utc)).isoformat()
        if current_review and current_review.get("approved") and changed:
            source_changed = current_review.get("evidenceVersion") != version
            reason = "source_evidence_changed" if source_changed else "review_evidence_changed"
            conn.execute(
                """INSERT INTO settlement_review_revisions(
                       comparison_id,event,evidence_version,recorded_at,reviewer,payload,
                       reason,invalidated_by_evidence_version
                   ) VALUES(?,?,?,?,?,?,?,?)""",
                (
                    data["comparisonId"], "approval_invalidated",
                    current_review["evidenceVersion"], reviewed_at, reviewer,
                    json.dumps(current_review, allow_nan=False), reason, version,
                ),
            )
        # A changed checklist must first be saved unapproved, then explicitly approved.
        approved = data["approve"] and data["compatible"] and not changed
        review = {"evidenceVersion": version, "evidence": evidence, "compatible": data["compatible"],
                  "approved": approved, "reviewer": reviewer,
                  "reviewedAt": reviewed_at,
                  "status": "incompatible" if not data["compatible"] else
                            "owner_rules_reviewed" if approved else "candidate"}
        conn.execute(
            """INSERT INTO settlement_review_revisions(
                   comparison_id,event,evidence_version,recorded_at,reviewer,payload
               ) VALUES(?,?,?,?,?,?)""",
            (
                data["comparisonId"], "saved", version, reviewed_at, reviewer,
                json.dumps(review, allow_nan=False),
            ),
        )
        conn.execute("""INSERT INTO settlement_reviews(comparison_id,payload) VALUES(?,?)
                     ON CONFLICT(comparison_id) DO UPDATE SET payload=excluded.payload""",
                     (data["comparisonId"], json.dumps(review, allow_nan=False)))
        conn.commit()
        return review
    finally:
        conn.close()


if __name__ == "__main__":
    import sys
    from .arb_alert_bot import runtime_path
    from .store import connect_store

    parser = argparse.ArgumentParser()
    parser.add_argument("--reviewer")
    parser.add_argument("--history-for", type=int)
    args = parser.parse_args()
    try:
        path = runtime_path("ARB_DB_PATH", "arb_scanner.db")
        if args.history_for is not None:
            conn = connect_store(path, readonly=True)
            try:
                conn.execute("PRAGMA query_only=ON")
                comparison = conn.execute(
                    "SELECT payload FROM hedge_comparisons WHERE id=?",
                    (args.history_for,),
                ).fetchone()
                if not comparison:
                    raise ValueError("Comparison not found.")
                payload = json.loads(comparison[0])
                print(json.dumps({
                    "comparisonId": args.history_for,
                    "currentEvidenceVersion": evidence_version(payload),
                    "history": list_review_history(conn, args.history_for, payload),
                }, ensure_ascii=False))
            finally:
                conn.close()
            raise SystemExit(0)
        if not args.reviewer:
            raise ValueError("Verified reviewer required.")
        data = json.loads(sys.stdin.read(65000))
        print(json.dumps(save_review(path, data, args.reviewer), ensure_ascii=False))
    except (ValueError, KeyError, TypeError):
        print(json.dumps({"error": "Invalid or changed settlement evidence. Reload the comparison."}))
        raise SystemExit(2)
