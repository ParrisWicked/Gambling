"""Owner-only promotion drafts, reviews and deterministic bonus-bet estimates.

Promotional copy is stored as untrusted evidence. This module never follows
instructions contained in that copy and never places wagers or posts a ledger
entry.
"""

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_FLOOR

from .arb_alert_bot import init_db, runtime_path
from .hedging import decimal_odds
from .kalshi import number
from .ladder_math import consume, validate_fee
from .ledger import allocation_check, get_snapshot
from .spending import BudgetBlocked, reserve_request, settle_request
from .spending_status import budget_status, settings

MAX_SOURCE_CHARS = 20_000
MAX_EVIDENCE_CHARS = 800
FIELD_KEYS = (
    "promotionType", "amountCents", "qualifyingDepositCents", "qualifyingStakeCents",
    "minimumOddsAmerican", "stakeReturn", "optIn", "deadline",
    "wageringRequirement", "exclusions", "applicableCapCents", "capNotes",
)
PROMOTION_TYPES = {"risk_free_bet", "bonus_bet", "deposit_match", "odds_boost", "other"}
STAKE_RETURNS = {"returned", "returned_as_cash", "not_returned", "unknown"}
OPT_IN_VALUES = {"required", "not_required", "unknown"}
DECISIONS = {"approve", "reject", "archive"}


class PromotionError(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _loads(value):
    return json.loads(value)


def _owner(value):
    if not isinstance(value, str) or not value or len(value) > 300:
        raise PromotionError("Verified owner identity is required.")
    return value


def _text(value, label, limit, *, nullable=True):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise PromotionError(f"{label} must be text within the allowed length.")
    return value.strip()


def _integer(value, label, *, nullable=True, minimum=0, maximum=100_000_000):
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise PromotionError(f"{label} must be a whole number from {minimum} to {maximum}.")
    return value


def _utf16_slice(text, start, end):
    encoded = text.encode("utf-16-le")
    try:
        return encoded[start * 2:end * 2].decode("utf-16-le")
    except UnicodeDecodeError:
        return None


def _utf16_offset(text, codepoint_offset):
    return len(text[:codepoint_offset].encode("utf-16-le")) // 2


def _default_payload():
    return {
        **{key: None for key in FIELD_KEYS},
        "evidence": {key: None for key in FIELD_KEYS},
        "contradictions": [],
    }


def _normalize_payload(value, source_text, *, strict_offsets=False):
    if not isinstance(value, dict) or set(value) - (set(FIELD_KEYS) | {"evidence", "contradictions"}):
        raise PromotionError("Promotion fields contain unsupported properties.")
    result = _default_payload()
    for key in FIELD_KEYS:
        current = value.get(key)
        if key == "promotionType":
            current = _text(current, key, 40)
            if current is not None and current not in PROMOTION_TYPES:
                raise PromotionError("Unsupported promotion type value.")
        elif key in {"amountCents", "qualifyingDepositCents", "qualifyingStakeCents", "applicableCapCents"}:
            current = _integer(current, key)
            if key == "amountCents" and current == 0:
                raise PromotionError("Promotion amount must be greater than zero.")
        elif key == "minimumOddsAmerican":
            current = _integer(current, key, minimum=-100_000, maximum=100_000)
            if current == 0:
                raise PromotionError("Minimum odds cannot be zero.")
        elif key == "stakeReturn":
            current = _text(current, key, 30)
            if current is not None and current not in STAKE_RETURNS:
                raise PromotionError("Stake-return treatment must be returned, not_returned, or unknown.")
            if current == "unknown":
                current = None
        elif key == "optIn":
            current = _text(current, key, 30)
            if current is not None and current not in OPT_IN_VALUES:
                raise PromotionError("Opt-in treatment must be required or not_required.")
            if current == "unknown":
                current = None
        else:
            current = _text(current, key, 1500)
        result[key] = current

    contradictions = value.get("contradictions", [])
    if not isinstance(contradictions, list) or len(contradictions) > 30:
        raise PromotionError("Contradictions must be a bounded list.")
    normalized_conflicts = []
    for index, item in enumerate(contradictions):
        if not isinstance(item, dict) or set(item) - {"description", "sourceEvidence"}:
            raise PromotionError("Each contradiction must include a description and exact source excerpts.")
        description = _text(item.get("description"), "contradiction", 500, nullable=False)
        excerpts = item.get("sourceEvidence")
        if not isinstance(excerpts, list) or not 2 <= len(excerpts) <= 4:
            raise PromotionError("Each contradiction must include two to four source excerpts.")
        normalized_excerpts = []
        for excerpt in excerpts:
            if not isinstance(excerpt, dict) or set(excerpt) - {"quote", "start", "end"}:
                raise PromotionError("Contradiction source evidence is invalid.")
            quote = _text(excerpt.get("quote"), "contradiction evidence quote",
                          MAX_EVIDENCE_CHARS, nullable=False)
            start, end = excerpt.get("start"), excerpt.get("end")
            if not strict_offsets and start is None and end is None:
                codepoint_start = source_text.find(quote)
                if codepoint_start >= 0:
                    start = _utf16_offset(source_text, codepoint_start)
                    end = _utf16_offset(source_text, codepoint_start + len(quote))
                else:
                    start, end = -1, -1
            if (isinstance(start, bool) or not isinstance(start, int) or
                    isinstance(end, bool) or not isinstance(end, int) or start < 0 or
                    end <= start or end > len(source_text.encode("utf-16-le")) // 2 or
                    _utf16_slice(source_text, start, end) != quote):
                raise PromotionError(f"Contradiction {index + 1} evidence offsets do not match the original terms.")
            normalized_excerpts.append({"quote": quote, "start": start, "end": end})
        if len({e["quote"] for e in normalized_excerpts}) < 2:
            raise PromotionError("Contradiction evidence must identify distinct source excerpts.")
        normalized_conflicts.append({"description": description, "sourceEvidence": normalized_excerpts})
    result["contradictions"] = normalized_conflicts
    raw_evidence = value.get("evidence", {})
    if not isinstance(raw_evidence, dict) or set(raw_evidence) - set(FIELD_KEYS):
        raise PromotionError("Evidence contains unsupported fields.")
    for key in FIELD_KEYS:
        item = raw_evidence.get(key)
        if item is None:
            continue
        if not isinstance(item, dict) or set(item) - {"quote", "start", "end"}:
            raise PromotionError(f"Evidence for {key} is invalid.")
        quote = _text(item.get("quote"), f"{key} evidence quote", MAX_EVIDENCE_CHARS, nullable=False)
        start, end = item.get("start"), item.get("end")
        if strict_offsets:
            if (isinstance(start, bool) or not isinstance(start, int) or
                    isinstance(end, bool) or not isinstance(end, int) or
                    start < 0 or end <= start or end > len(source_text.encode("utf-16-le")) // 2 or
                    _utf16_slice(source_text, start, end) != quote):
                raise PromotionError(f"Evidence offsets for {key} do not match the original terms.")
        else:
            if start is None and end is None:
                codepoint_start = source_text.find(quote)
                if codepoint_start >= 0:
                    start = _utf16_offset(source_text, codepoint_start)
                    end = _utf16_offset(source_text, codepoint_start + len(quote))
                else:
                    start, end = -1, -1
            if (isinstance(start, bool) or not isinstance(start, int) or
                    isinstance(end, bool) or not isinstance(end, int) or
                    start < 0 or end <= start or end > len(source_text.encode("utf-16-le")) // 2 or
                    _utf16_slice(source_text, start, end) != quote):
                raise PromotionError(f"Evidence for {key} must be an exact excerpt from the original terms.")
        result["evidence"][key] = {"quote": quote, "start": start, "end": end}
    return result


def _row(conn, promotion_id, owner):
    row = conn.execute(
        """SELECT id,owner,version,source_text,payload,status,created_at,updated_at
           FROM promotion_drafts WHERE id=? AND owner=?""",
        (promotion_id, owner),
    ).fetchone()
    if not row:
        raise PromotionError("Promotion draft was not found.")
    keys = ("id", "_owner", "version", "sourceText", "payload", "status", "createdAt", "updatedAt")
    record = dict(zip(keys, row))
    record.pop("_owner", None)
    record["payload"] = _loads(record["payload"])
    record["reviews"] = [
        {"id": review[0], "version": review[1], "decision": review[2],
         "payload": _loads(review[3]), "reviewer": review[4], "reviewedAt": review[5]}
        for review in conn.execute(
            """SELECT id,version,decision,payload,reviewer,reviewed_at FROM promotion_reviews
               WHERE promotion_id=? ORDER BY reviewed_at DESC""", (promotion_id,)
        )
    ]
    calc = conn.execute(
        """SELECT inputs,result,calculated_at FROM promotion_calculations
           WHERE promotion_id=? AND version=? ORDER BY calculated_at DESC LIMIT 1""",
        (promotion_id, record["version"]),
    ).fetchone()
    record["calculation"] = (
        {"inputs": _loads(calc[0]), "result": _loads(calc[1]), "calculatedAt": calc[2]}
        if calc else None
    )
    return record


def list_promotions(conn, owner):
    owner = _owner(owner)
    ids = [r[0] for r in conn.execute(
        "SELECT id FROM promotion_drafts WHERE owner=? ORDER BY updated_at DESC", (owner,)
    )]
    return {"promotions": [_row(conn, promotion_id, owner) for promotion_id in ids],
            "budget": budget_status(conn)}


def create_promotion(conn, owner, source_text):
    owner = _owner(owner)
    source_text = _text(source_text, "Original terms", MAX_SOURCE_CHARS, nullable=False)
    if source_text is None:
        source_text = ""
    now, promotion_id = _now(), str(uuid.uuid4())
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """INSERT INTO promotion_drafts
               (id,owner,version,source_text,payload,status,created_at,updated_at)
               VALUES (?,?,1,?,?,'draft',?,?)""",
            (promotion_id, owner, source_text, _json(_default_payload()), now, now),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return _row(conn, promotion_id, owner)


def save_promotion(conn, owner, promotion_id, expected_version, source_text, payload):
    owner = _owner(owner)
    source_text = _text(source_text, "Original terms", MAX_SOURCE_CHARS, nullable=False)
    if source_text is None:
        source_text = ""
    row = conn.execute(
        "SELECT version,status FROM promotion_drafts WHERE id=? AND owner=?",
        (promotion_id, owner),
    ).fetchone()
    if not row:
        raise PromotionError("Promotion draft was not found.")
    if row[0] != expected_version:
        raise PromotionError("This draft changed in another view. Reload before saving.")
    if row[1] == "archived":
        raise PromotionError("Archived promotions cannot be edited.")
    normalized = _normalize_payload(payload, source_text)
    now = _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        updated = conn.execute(
            """UPDATE promotion_drafts SET version=version+1,source_text=?,payload=?,status='draft',updated_at=?
               WHERE id=? AND owner=? AND version=?""",
            (source_text, _json(normalized), now, promotion_id, owner, expected_version),
        ).rowcount
        if not updated:
            raise PromotionError("This draft changed in another view. Reload before saving.")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return _row(conn, promotion_id, owner)


def begin_extraction(conn, owner, promotion_id, expected_version, request_id):
    owner = _owner(owner)
    try:
        request_id = str(uuid.UUID(request_id))
    except (ValueError, TypeError, AttributeError):
        raise PromotionError("An extraction request ID must be a UUID.") from None
    now = _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT version,status,source_text FROM promotion_drafts WHERE id=? AND owner=?",
            (promotion_id, owner),
        ).fetchone()
        if not row:
            raise PromotionError("Promotion draft was not found.")
        existing = conn.execute(
            "SELECT promotion_id,state FROM promotion_extractions WHERE request_id=?", (request_id,)
        ).fetchone()
        if existing:
            if existing[0] != promotion_id:
                raise PromotionError("Extraction request ID was already used.")
            conn.commit()
            return {"replay": True, "state": existing[1], "promotion": _row(conn, promotion_id, owner)}
        if row[0] != expected_version or row[1] not in {"draft", "rejected"}:
            raise PromotionError("Reload this editable draft before extracting terms.")
        if not row[2].strip():
            raise PromotionError("Paste the full original terms before asking Gemini to extract them.")
        active = conn.execute(
            """SELECT 1 FROM promotion_extractions WHERE promotion_id=? AND state='in_flight' LIMIT 1""",
            (promotion_id,),
        ).fetchone()
        if active:
            raise PromotionError("An extraction is already running for this promotion.")
        conn.execute(
            """INSERT INTO promotion_extractions
               (request_id,promotion_id,expected_version,state,created_at,updated_at)
               VALUES (?,?,?,'in_flight',?,?)""",
            (request_id, promotion_id, expected_version, now, now),
        )
        conn.commit()
        return {"replay": False, "sourceText": row[2]}
    except BaseException:
        conn.rollback()
        raise


def finish_extraction(conn, request_id, *, payload=None):
    extraction = conn.execute(
        """SELECT promotion_id,expected_version,state FROM promotion_extractions WHERE request_id=?""",
        (request_id,),
    ).fetchone()
    if not extraction:
        raise PromotionError("Extraction request was not recorded.")
    promotion_id, expected_version, state = extraction
    if state == "succeeded":
        return {"replay": True}
    if state != "in_flight":
        raise PromotionError("This extraction request has already ended.")
    row = conn.execute(
        "SELECT version,source_text FROM promotion_drafts WHERE id=?", (promotion_id,)
    ).fetchone()
    if not row or row[0] != expected_version:
        raise PromotionError("The draft changed while Gemini was extracting. Review and retry manually.")
    now = _now()
    if payload is None:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "UPDATE promotion_extractions SET state='failed',updated_at=? WHERE request_id=?",
            (now, request_id),
        )
        conn.commit()
        return {"replay": False}
    normalized = _normalize_payload(payload, row[1], strict_offsets=True)
    for key in FIELD_KEYS:
        if normalized[key] is not None and normalized["evidence"][key] is None:
            raise PromotionError(f"Gemini did not provide source evidence for {key}.")
    conn.execute("BEGIN IMMEDIATE")
    try:
        updated = conn.execute(
            """UPDATE promotion_drafts SET version=version+1,payload=?,status='draft',updated_at=?
               WHERE id=? AND version=? AND status IN ('draft','rejected')""",
            (_json(normalized), now, promotion_id, expected_version),
        ).rowcount
        if not updated:
            raise PromotionError("The draft changed while Gemini was extracting.")
        conn.execute(
            "UPDATE promotion_extractions SET state='succeeded',updated_at=? WHERE request_id=?",
            (now, request_id),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    owner = conn.execute("SELECT owner FROM promotion_drafts WHERE id=?", (promotion_id,)).fetchone()[0]
    return {"replay": False, "promotion": _row(conn, promotion_id, owner)}


def review_promotion(conn, owner, promotion_id, expected_version, decision, reviewer):
    owner, reviewer = _owner(owner), _owner(reviewer)
    if decision not in DECISIONS:
        raise PromotionError("Choose approve, reject, or archive.")
    record = _row(conn, promotion_id, owner)
    if record["version"] != expected_version:
        raise PromotionError("This draft changed in another view. Reload before reviewing.")
    if record["status"] == "archived":
        raise PromotionError("Archived promotions cannot be reviewed.")
    if decision == "approve":
        payload = _normalize_payload(record["payload"], record["sourceText"])
        missing = [key for key in FIELD_KEYS if payload[key] is None]
        missing_evidence = [key for key in FIELD_KEYS if payload["evidence"][key] is None]
        if payload["contradictions"]:
            raise PromotionError("Resolve all contradictory terms before approval.")
        if missing or missing_evidence:
            fields = sorted(set(missing + missing_evidence))
            raise PromotionError("Complete every promotion condition and attach exact source evidence: " +
                                 ", ".join(fields) + ".")
    new_status = {"approve": "approved", "reject": "rejected", "archive": "archived"}[decision]
    review_id, now = str(uuid.uuid4()), _now()
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(
            """INSERT INTO promotion_reviews
               (id,promotion_id,version,decision,payload,reviewer,reviewed_at)
               VALUES (?,?,?,?,?,?,?)""",
            (review_id, promotion_id, expected_version, decision,
             _json(record["payload"]), reviewer, now),
        )
        updated = conn.execute(
            """UPDATE promotion_drafts SET status=?,updated_at=?
               WHERE id=? AND owner=? AND version=?""",
            (new_status, now, promotion_id, owner, expected_version),
        ).rowcount
        if not updated:
            raise PromotionError("This draft changed in another view. Reload before reviewing.")
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return _row(conn, promotion_id, owner)


def _calculate_bonus_bet(conn, payload, inputs):
    if payload["promotionType"] != "bonus_bet":
        return {"supported": False,
                "explanation": "This promotion type is explanation-only; no ROI was estimated."}
    if payload["stakeReturn"] not in {"returned_as_cash", "not_returned"}:
        return {"supported": False,
                "explanation": "The bonus-bet stake treatment must explicitly say returned as cash or not returned; ambiguous payout treatment is not modeled, so no ROI was estimated."}
    if payload["qualifyingDepositCents"] != 0 or payload["qualifyingStakeCents"] != 0:
        return {"supported": False,
                "explanation": "This offer requires a deposit or qualifying cash stake. That multi-stage outcome is not modeled; no ROI was estimated."}
    wagering_text = " ".join((payload["wageringRequirement"] or "").strip().casefold().rstrip(".!").split())
    if wagering_text not in {
        "no wagering requirement",
        "no playthrough requirement",
        "no rollover requirement",
        "no wagering or playthrough requirement",
        "no wagering/playthrough requirement",
        "zero wagering requirement",
        "zero playthrough requirement",
        "0x wagering requirement",
        "0x playthrough requirement",
        "0x rollover requirement",
    }:
        return {"supported": False,
                "explanation": "A clear no-wagering requirement statement is required; additional playthrough is not modeled, so no ROI was estimated."}
    if payload["applicableCapCents"] is not None and payload["amountCents"] > payload["applicableCapCents"]:
        return {"supported": False,
                "explanation": "The entered bonus amount exceeds its reviewed applicable cap; no ROI was estimated."}
    try:
        odds = decimal_odds(inputs["sportsbookOddsAmerican"])
        minimum = decimal_odds(payload["minimumOddsAmerican"])
        comparison_id = inputs["comparisonId"]
        account_id = inputs["ledgerAccountId"]
    except (KeyError, TypeError, InvalidOperation, ValueError):
        raise PromotionError("Select a saved reviewed market and prediction-market ledger account.") from None
    if odds < minimum:
        raise PromotionError("Actual sportsbook odds are shorter than the promotion's qualifying minimum.")
    if isinstance(comparison_id, bool) or not isinstance(comparison_id, int) or comparison_id < 1:
        raise PromotionError("Choose a valid saved comparison.")
    if not isinstance(account_id, str) or not account_id or len(account_id) > 120:
        raise PromotionError("Choose a prediction-market ledger account.")
    budget_cents = _integer(inputs.get("capitalBudgetCents"), "Capital budget", minimum=1)
    comparison = conn.execute(
        "SELECT payload FROM hedge_comparisons WHERE id=?", (comparison_id,)
    ).fetchone()
    if not comparison:
        return {"supported": False, "explanation": "The selected saved comparison no longer exists; no ROI was estimated."}
    comparison = _loads(comparison[0])
    if comparison.get("americanOdds") != inputs["sportsbookOddsAmerican"]:
        return {"supported": False,
                "explanation": "The current sportsbook odds entered do not match the selected saved quote snapshot; refresh the comparison before calculating."}
    from .settlement_review import read_review
    review = read_review(conn, comparison_id, comparison)
    if not review or review.get("approved") is not True or review.get("status") != "owner_rules_reviewed":
        return {"supported": False, "explanation": "The saved market's settlement rules are not currently owner-approved; no ROI was estimated."}
    from .cross_platform_data import quote_status
    if quote_status(comparison, datetime.now(timezone.utc)) != "snapshot":
        return {"supported": False, "explanation": "The saved sportsbook/exchange quote snapshot is stale or unknown; refresh and review it before calculating."}
    ladder = comparison.get("ladder")
    try:
        multiplier, fee_type = validate_fee(comparison["feeType"], comparison["feeMultiplier"]), comparison["feeType"]
        if not isinstance(ladder, dict) or ladder.get("complete") is not True or not ladder.get("levels"):
            raise ValueError("The saved orderbook ladder is incomplete.")
        depth = min(10_000, sum(int(level["available"]) for level in ladder["levels"]))
        if not 1 <= depth <= 10_000:
            raise ValueError("The saved orderbook has no bounded whole-contract depth.")
    except (KeyError, TypeError, ValueError, OverflowError):
        return {"supported": False, "explanation": "The selected saved ladder or fee schedule is incomplete or unsupported; no ROI was estimated."}

    snapshot = get_snapshot(conn)
    account = next((a for a in snapshot["accounts"] if a["id"] == account_id), None)
    if not account or account.get("platform") != "prediction_market":
        raise PromotionError("Choose an existing prediction-market ledger account.")
    if account.get("complete") is not True or account.get("openingKnown") is not True:
        return {"supported": False, "explanation": "The selected ledger account has incomplete owner-reported cash history; no ROI was estimated."}
    capital_limit = account["availableCents"]
    if budget_cents is not None:
        capital_limit = min(capital_limit, budget_cents)
    if account.get("limitMode") == "block":
        if account.get("maxPositionCents") is not None:
            capital_limit = min(capital_limit, account["maxPositionCents"])
        if account.get("maxExposureCents") is not None:
            capital_limit = min(capital_limit, account["maxExposureCents"] - account["committedCents"])
    if capital_limit <= 0:
        return {"supported": False, "explanation": "The selected ledger account has no available capital under its recorded limits; no ROI was estimated."}

    bonus = Decimal(payload["amountCents"]) / 100
    best = None
    for n in range(1, depth + 1):
        try:
            fill = consume(ladder, n, multiplier, fee_type)
        except (KeyError, TypeError, ValueError, InvalidOperation):
            return {"supported": False, "explanation": "The selected saved ladder could not be safely simulated; no ROI was estimated."}
        if fill["fullySized"] is not True:
            continue
        cost, fee = number(fill["contractCost"]), number(fill["feeEstimate"])
        capital = cost + fee
        if capital * 100 > capital_limit:
            continue
        sportsbook_payout = bonus * (
            odds if payload["stakeReturn"] == "returned_as_cash" else odds - 1
        )
        book_return = (sportsbook_payout - capital).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
        exchange_return = (Decimal(n) - capital).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
        worst = min(book_return, exchange_return)
        row = (worst, -capital, n, cost, fee, book_return, exchange_return, capital, fill)
        if best is None or row[:2] > best[:2]:
            best = row
    if best is None:
        return {"supported": False,
                "explanation": "The supplied capital budget cannot cover one hedged contract; no ROI was estimated."}
    worst, _, n, cost, fee, book_net, contract_net, capital, fill = best
    roi = (worst / capital * 100).quantize(Decimal("0.01"), rounding=ROUND_FLOOR)
    allocation = allocation_check(conn, {
        "allocations": [{"accountId": account_id, "amountCents": int(capital * 100)}],
    })
    if not allocation["allowed"]:
        return {"supported": False, "explanation": "The ledger's current recorded balance or blocking exposure limits do not permit this modeled capital; no ROI was estimated.",
                "ledgerWarnings": allocation["warnings"]}
    return {
        "supported": True,
        "promotionType": "bonus_bet",
        "stakeReturn": payload["stakeReturn"],
        "currency": "USD",
        "bonusAmountCents": payload["amountCents"],
        "sportsbookOddsAmerican": inputs["sportsbookOddsAmerican"],
        "comparisonId": comparison_id,
        "ledgerAccountId": account_id,
        "exchangeContracts": n,
        "contractPrice": fill["vwap"],
        "contractCostCents": int(cost * 100),
        "feeEstimateCents": int(fee * 100),
        "ladderAllocations": fill["allocations"],
        "slippageCents": fill["slippageCents"],
        "feeVersion": fill["feeVersion"],
        "feeNote": fill["feeNote"],
        "requiredCapitalCents": int(capital * 100),
        "cashStakeRequiredCents": 0,
        "netIfSportsbookWinsCents": int(book_net * 100),
        "netIfExchangeWinsCents": int(contract_net * 100),
        "worstCaseNetCents": int(worst * 100),
        "roiPct": str(roi),
        "settlementAssumptions": [
            "The sportsbook and binary contract settle on exactly opposite outcomes.",
            "Neither venue pushes, voids, partially settles, or changes the market.",
            "A winning contract pays $1; contract cost and estimated fee are rounded up to cents.",
            ("The bonus stake is explicitly returned as cash under the reviewed terms."
             if payload["stakeReturn"] == "returned_as_cash" else
             "The bonus stake is explicitly not returned under the reviewed terms."),
            "Qualifying cash deposit and stake requirements are both explicitly zero.",
            "The reviewed terms state there is no wagering, playthrough, or rollover requirement.",
            "The saved comparison has an approved rules review; re-check the complete terms and current executable prices.",
            "The selected owner-entered ledger account passed a modeled capital/limit check; no balance was reserved or posted.",
        ],
        "ledgerWarnings": allocation["warnings"],
    }


def calculate_promotion(conn, owner, promotion_id, expected_version, inputs):
    owner = _owner(owner)
    record = _row(conn, promotion_id, owner)
    if record["version"] != expected_version or record["status"] != "approved":
        raise PromotionError("Only the current approved version can be calculated.")
    if not isinstance(inputs, dict) or set(inputs) - {
        "sportsbookOddsAmerican", "comparisonId", "ledgerAccountId", "capitalBudgetCents",
    }:
        raise PromotionError("Calculation inputs contain unsupported fields.")
    conn.execute("BEGIN")
    try:
        result = _calculate_bonus_bet(conn, record["payload"], inputs)
        comparison_id = inputs.get("comparisonId")
        if isinstance(comparison_id, int) and not isinstance(comparison_id, bool) and comparison_id > 0:
            comparison_row = conn.execute(
                "SELECT payload FROM hedge_comparisons WHERE id=?", (comparison_id,)
            ).fetchone()
            if comparison_row:
                comparison = _loads(comparison_row[0])
                from .settlement_review import list_review_history, read_review
                result["marketAssumptions"] = {
                    "comparisonId": comparison_id,
                    "marketSnapshot": comparison,
                    "settlementReview": read_review(conn, comparison_id, comparison),
                    "settlementReviewHistory": list_review_history(conn, comparison_id, comparison),
                }
        calculation_id, now = str(uuid.uuid4()), _now()
        conn.execute(
            """INSERT INTO promotion_calculations
               (id,promotion_id,version,inputs,result,calculated_at) VALUES (?,?,?,?,?,?)""",
            (calculation_id, promotion_id, expected_version, _json(inputs), _json(result), now),
        )
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return _row(conn, promotion_id, owner)


def export_promotion(conn, owner, promotion_id):
    """Build a read-only, owner-scoped packet with all saved review/calculation history."""
    owner = _owner(owner)
    record = _row(conn, promotion_id, owner)
    reviews = [
        {
            "id": row[0], "version": row[1], "decision": row[2],
            "payload": _loads(row[3]), "reviewer": row[4], "reviewedAt": row[5],
        }
        for row in conn.execute(
            """SELECT id,version,decision,payload,reviewer,reviewed_at
               FROM promotion_reviews WHERE promotion_id=?
               ORDER BY version,reviewed_at,id""",
            (promotion_id,),
        )
    ]
    calculations = [
        {
            "id": row[0], "version": row[1], "inputs": _loads(row[2]),
            "result": _loads(row[3]), "calculatedAt": row[4],
        }
        for row in conn.execute(
            """SELECT id,version,inputs,result,calculated_at
               FROM promotion_calculations WHERE promotion_id=?
               ORDER BY version,calculated_at,id""",
            (promotion_id,),
        )
    ]
    return {
        "packetType": "promotion_audit_packet",
        "packetVersion": 1,
        "generatedAt": _now(),
        "estimateClassification": "historical estimate only",
        "quoteClassification": "not a live quote",
        "textEncodingNote": "Formula-like text cells are prefixed with an apostrophe for spreadsheet safety.",
        "promotion": {
            "id": record["id"],
            "version": record["version"],
            "status": record["status"],
            "sourceText": record["sourceText"],
            "payload": record["payload"],
            "createdAt": record["createdAt"],
            "updatedAt": record["updatedAt"],
        },
        "reviews": reviews,
        "calculations": calculations,
    }


def reserve_gemini(conn, estimated_tokens):
    config = settings()["gemini"]
    cost = config["estimated_cost_per_call_micros"]
    if cost <= 0:
        raise BudgetBlocked("Set a positive owner-approved estimated Gemini cost per call before extraction.")
    if isinstance(estimated_tokens, bool) or not isinstance(estimated_tokens, int) or not 8192 <= estimated_tokens <= 30_000:
        raise PromotionError("Estimated token reservation is outside the allowed range.")
    request_id = reserve_request(conn, "gemini", tokens=estimated_tokens, credits=cost)
    conn.commit()
    return {"requestId": request_id, "estimatedTokens": estimated_tokens, "estimatedCostMicros": cost}


def settle_gemini(conn, request_id, succeeded, actual_tokens=None):
    if actual_tokens is not None:
        actual_tokens = _integer(actual_tokens, "Actual token count", minimum=0, maximum=30_000)
    settle_request(conn, request_id, succeeded=succeeded, actual_tokens=actual_tokens)
    conn.commit()


def _connection(db_path=None):
    path = db_path or runtime_path("ARB_DB_PATH", "arb_scanner.db")
    return init_db(path, allow_create=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Owner-reviewed promotion store and estimates.")
    parser.add_argument("action", choices=(
        "list", "create", "save", "begin-extraction", "finish-extraction",
        "review", "calculate", "export", "reserve-gemini", "settle-gemini",
    ))
    parser.add_argument("--db")
    parser.add_argument("--owner")
    parser.add_argument("--promotion-id")
    parser.add_argument("--request-id")
    parser.add_argument("--version", type=int)
    parser.add_argument("--decision")
    parser.add_argument("--succeeded", choices=("true", "false"))
    parser.add_argument("--actual-tokens", type=int)
    parser.add_argument("--estimated-tokens", type=int)
    args = parser.parse_args(argv)
    raw = sys.stdin.read(100_001)
    if len(raw) > 100_000:
        print(json.dumps({"error": "Promotion request exceeds the input size limit."}))
        return 2
    try:
        data = json.loads(raw) if raw else {}
        conn = _connection(args.db)
        try:
            if args.action == "list":
                result = list_promotions(conn, args.owner)
            elif args.action == "create":
                result = create_promotion(conn, args.owner, data.get("sourceText", ""))
            elif args.action == "save":
                result = save_promotion(conn, args.owner, args.promotion_id, args.version,
                                        data["sourceText"], data["payload"])
            elif args.action == "begin-extraction":
                result = begin_extraction(conn, args.owner, args.promotion_id, args.version, args.request_id)
            elif args.action == "finish-extraction":
                result = finish_extraction(conn, args.request_id, payload=data.get("payload"))
            elif args.action == "review":
                result = review_promotion(conn, args.owner, args.promotion_id, args.version,
                                          args.decision, data.get("reviewer"))
            elif args.action == "calculate":
                result = calculate_promotion(conn, args.owner, args.promotion_id, args.version,
                                             data["inputs"])
            elif args.action == "export":
                conn.execute("PRAGMA query_only=ON")
                result = export_promotion(conn, args.owner, args.promotion_id)
            elif args.action == "reserve-gemini":
                result = reserve_gemini(conn, args.estimated_tokens)
            else:
                settle_gemini(conn, args.request_id, args.succeeded == "true", args.actual_tokens)
                result = {"settled": True}
            print(_json(result))
        finally:
            conn.close()
        return 0
    except (PromotionError, BudgetBlocked, KeyError, TypeError, ValueError) as exc:
        print(_json({"error": str(exc)}))
        return getattr(exc, "code", 2) or 2
    except Exception:
        print(_json({"error": "Promotion store is unavailable."}))
        return 3


if __name__ == "__main__":
    sys.exit(main())
