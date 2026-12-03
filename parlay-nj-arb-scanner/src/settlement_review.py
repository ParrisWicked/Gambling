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
        # A changed checklist must first be saved unapproved, then explicitly approved.
        approved = data["approve"] and data["compatible"] and not changed
        review = {"evidenceVersion": version, "evidence": evidence, "compatible": data["compatible"],
                  "approved": approved, "reviewer": reviewer,
                  "reviewedAt": (now or datetime.now(timezone.utc)).isoformat(),
                  "status": "incompatible" if not data["compatible"] else
                            "owner_rules_reviewed" if approved else "candidate"}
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--reviewer", required=True)
    args = parser.parse_args()
    try:
        data = json.loads(sys.stdin.read(65000))
        print(json.dumps(save_review(runtime_path("ARB_DB_PATH", "arb_scanner.db"), data, args.reviewer),
                         ensure_ascii=False))
    except (ValueError, KeyError, TypeError):
        print(json.dumps({"error": "Invalid or changed settlement evidence. Reload the comparison."}))
        raise SystemExit(2)
