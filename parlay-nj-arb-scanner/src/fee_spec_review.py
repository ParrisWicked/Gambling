"""Manual, offline comparison of explicitly reviewed exchange fee documentation."""

import argparse
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "fee_spec_baseline.json"
STATE_PATH = ROOT / "fee_spec_review.json"
FEE_SPEC_VERSION = "kalshi-official-fees-verified-2026-12-03"
FEE_SPEC_REVIEW_INTERVAL_DAYS = 90


def _read_json(path):
    with Path(path).open(encoding="utf-8") as source:
        return json.load(source)


def _rules_fingerprint(document):
    rules = document.get("feeRules")
    if not isinstance(rules, dict) or not rules:
        raise ValueError("Documentation extract must contain non-empty feeRules.")
    encoded = json.dumps(rules, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def compare_fee_documentation(document, approved=False):
    """Compare a human-extracted doc snapshot; do not update or accept any model."""
    if not approved:
        return {
            "status": "approval_required",
            "changed": False,
            "warning": "No fee-specification check was recorded. Explicit approval is required.",
        }
    baseline = _read_json(BASELINE_PATH)
    observed = _rules_fingerprint(document)
    expected = _rules_fingerprint(baseline)
    changed = observed != expected
    return {
        "status": "changed" if changed else "current",
        "changed": changed,
        "observedFingerprint": observed,
        "warning": (
            "Research warning: the approved fee-specification check found changed rules. "
            "The existing fee model remains unchanged; review the official sources before relying on estimates."
            if changed else ""
        ),
    }


def record_fee_documentation_check(document, approved=False, checked_at=None, state_path=STATE_PATH):
    """Persist only the check result after an explicit, human-approved comparison."""
    if not approved:
        raise PermissionError("Pass approved=True only after explicitly reviewing the official fee sources.")
    result = compare_fee_documentation(document, approved=True)
    checked = checked_at or datetime.now(timezone.utc).date()
    if isinstance(checked, datetime):
        checked = checked.date()
    checked = date.fromisoformat(str(checked))
    state = {
        "checkedAt": checked.isoformat(),
        "status": result["status"],
        "observedFingerprint": result["observedFingerprint"],
    }
    Path(state_path).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    return {**result, **state}


def fee_spec_status(now=None, state_path=STATE_PATH):
    now = now or datetime.now(timezone.utc)
    today = now.date() if isinstance(now, datetime) else now
    state = _read_json(state_path)
    if state.get("status") not in {"current", "changed"}:
        raise ValueError("Fee-spec review state has an unsupported status.")
    checked = date.fromisoformat(state["checkedAt"])
    expected = _rules_fingerprint(_read_json(BASELINE_PATH))
    if state.get("status") == "current" and state.get("observedFingerprint") != expected:
        raise ValueError("Fee-spec review state does not match the verified baseline.")
    due = checked + timedelta(days=FEE_SPEC_REVIEW_INTERVAL_DAYS)
    changed = state.get("status") == "changed"
    overdue = today >= due
    status = "changed" if changed else "review_due" if overdue else "current"
    warning = ""
    if changed:
        warning = (
            "Research warning: an approved check found changed official fee rules. "
            "The existing fee model is unchanged; review the official sources before relying on estimates."
        )
    elif overdue:
        warning = (
            f"Research warning: the official fee specification was last verified {checked.isoformat()} "
            f"and is due for review by {due.isoformat()}. Recheck official fee rules before relying on estimates."
        )
    return {
        "feeSpecVersion": FEE_SPEC_VERSION,
        "feeSpecCheckedAt": checked.isoformat(),
        "feeSpecReviewDueAt": due.isoformat(),
        "feeSpecStatus": status,
        "feeSpecWarning": warning,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Compare a manually reviewed fee-spec extract; no network access or fee-model changes."
    )
    parser.add_argument("--document", required=True, help="Path to a stored JSON extract of reviewed official fee rules.")
    parser.add_argument(
        "--approve-check", action="store_true",
        help="Confirm that you explicitly reviewed the official documentation before recording the result.",
    )
    parser.add_argument("--state-file", default=str(STATE_PATH), help=argparse.SUPPRESS)
    args = parser.parse_args()
    document = _read_json(args.document)
    if not args.approve_check:
        print(json.dumps(compare_fee_documentation(document), indent=2))
        return 2
    print(json.dumps(record_fee_documentation_check(document, approved=True, state_path=args.state_file), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
