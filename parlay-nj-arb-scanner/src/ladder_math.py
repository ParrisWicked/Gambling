"""Offline, Decimal-only available-depth simulation; never an execution promise."""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from .kalshi import number
from .hedging import decimal_odds, ceil_cent, CENT, MAX_CONTRACTS
from .fee_spec_review import fee_spec_status

FEE_VERSION = "kalshi-quadratic-taker-2026-12-03"
FEE_NOTE = ("Quadratic taker model summed at each execution price, never VWAP. "
            "Reserve assumes worst micro-dollar trade-fee rounding per 0.01-contract fill, "
            "plus one cent balance-rounding allowance per consumed level, without rebates. "
            "Actual account precision, fill fragmentation and accumulator rebates can reduce fees. "
            "Not an exact charged fee; verify the order preview and actual fills.")


def validate_fee(fee_type, multiplier):
    mult = number(multiplier)
    if fee_type not in ("quadratic", "quadratic_with_maker_fees") or not 0 <= mult <= 10:
        raise ValueError("Unsupported exchange fee schedule.")
    return mult


def consume(ladder, requested, multiplier, fee_type="quadratic"):
    mult = validate_fee(fee_type, multiplier)
    n = number(requested)
    if n != n.to_integral_value() or not 1 <= n <= MAX_CONTRACTS:
        raise ValueError("Use 1–10,000 whole requested contracts.")
    remain, raw_cost, model, reserve = int(n), Decimal(0), Decimal(0), Decimal(0)
    allocations = []
    last = Decimal(0)
    for level in ladder["levels"]:
        price, depth = number(level["ask"]), number(level["available"])
        if not last < price < 1 or depth != depth.to_integral_value() or depth < 1:
            raise ValueError("Saved ladder is malformed or incorrectly ordered.")
        last = price
        take = min(remain, int(depth))
        if take:
            cost = price * take
            fee = Decimal(".07") * mult * take * price * (1 - price)
            # Counts have two decimals. This upper bound also covers smaller fills
            # at the same level; do not invent unknown resting-order boundaries.
            micro = (Decimal(".07") * mult * Decimal(".01") * price * (1-price)).quantize(
                Decimal(".000001"), rounding=ROUND_CEILING)
            bound = micro * 100 * take + CENT
            raw_cost += cost
            model += fee
            reserve += bound
            allocations.append({"ask": str(price), "available": int(depth), "contracts": take,
                                "cost": str(cost), "modelFee": str(fee)})
            remain -= take
    filled = int(n) - remain
    vwap = raw_cost / filled if filled else Decimal(0)
    best = number(ladder["levels"][0]["ask"]) if ladder["levels"] else Decimal(0)
    result = {"requestedContracts": int(n), "filledContracts": filled, "unfilledContracts": remain,
            "allocations": allocations, "contractCost": float(ceil_cent(raw_cost)),
            "rawContractCost": str(raw_cost), "vwap": float(vwap),
            "slippageCents": float((vwap - best) * 100) if filled else 0,
            "modelFee": float(model), "feeEstimate": float(ceil_cent(reserve)),
            "feeVersion": FEE_VERSION, "feeNote": FEE_NOTE,
            "depthComplete": ladder.get("complete") is True,
            "fullySized": remain == 0 and ladder.get("complete") is True}
    return result


def add_fee_provenance(sizing, now=None):
    """Attach current spec-review state without changing any historical fee math."""
    sizing.update(fee_spec_status(now))
    return sizing


def size_ladder(stake, american, ladder, requested, multiplier, fee_type="quadratic",
                include_provenance=True):
    stake, dec = number(stake), decimal_odds(american)
    if not Decimal(".01") <= stake <= 100000 or stake != stake.quantize(CENT):
        raise ValueError("Stake must have at most two decimals and be $0.01–$100,000.")
    fill = consume(ladder, requested, multiplier, fee_type)
    cost, fee = number(fill["contractCost"]), number(fill["feeEstimate"])
    outlay = stake + cost + fee
    book = (stake * dec - outlay).quantize(CENT, rounding=ROUND_FLOOR)
    exchange = (Decimal(fill["filledContracts"]) - outlay).quantize(CENT, rounding=ROUND_FLOOR)
    minimum = min(book, exchange)
    result = {**fill, "sportsbookStake": float(stake), "contracts": fill["filledContracts"],
            "contractPrice": fill["vwap"], "hedgeOutlay": float(cost+fee), "totalOutlay": float(outlay),
            "netIfSportsbookWins": float(book), "netIfKalshiWins": float(exchange),
            "minProfit": float(minimum), "roiPct": float((minimum/outlay*100).quantize(CENT, rounding=ROUND_FLOOR)),
            "unhedgedWorstCase": float(-stake), "liquidityLimited": not fill["fullySized"],
            "improvesWorstCase": minimum > -stake}
    return add_fee_provenance(result) if include_provenance else result


def hedge_ladder(stake, american, ladder, multiplier, fee_type="quadratic", requested=None):
    ideal = number(stake) * decimal_odds(american)
    target = requested if requested is not None else min(MAX_CONTRACTS, int(ideal.to_integral_value(rounding=ROUND_CEILING)))
    result = size_ladder(stake, american, ladder, target, multiplier, fee_type)
    if requested is None and ideal > MAX_CONTRACTS:
        result["liquidityLimited"] = True
        result["fullySized"] = False
        result["feeNote"] += " Required balanced payout exceeds the 10,000-contract simulation cap."
    return result


def optimize_ladder(budget, american, ladder, multiplier, step=1, fee_type="quadratic"):
    budget, step, dec = number(budget), number(step), decimal_odds(american)
    if not 1 <= budget <= 10000 or not Decimal(".01") <= step <= budget:
        raise ValueError("Invalid budget or stake step.")
    best = None
    depth = min(MAX_CONTRACTS, sum(l["available"] for l in ladder["levels"]))
    for n in range(1, depth+1):
        if consume(ladder, n, multiplier, fee_type)["contractCost"] > float(budget):
            break
        units = Decimal(n) / dec / step
        for count in {units.to_integral_value(rounding=ROUND_FLOOR), units.to_integral_value(rounding=ROUND_CEILING)}:
            stake = count * step
            if stake < step or stake != stake.quantize(CENT):
                continue
            row = size_ladder(stake, american, ladder, n, multiplier, fee_type,
                              include_provenance=False)
            if number(row["totalOutlay"]) <= budget and (
                best is None or (row["minProfit"], row["roiPct"]) > (best["minProfit"], best["roiPct"])):
                best = row
    if best and depth and best["contracts"] >= max(1, depth-1):
        # A balanced smaller position can fit the book while still being unable
        # to deploy the requested budget. Do not describe that as complete depth.
        next_cost = number(ladder["levels"][-1]["ask"]) + 1/dec + Decimal(".02")
        if budget - number(best["totalOutlay"]) >= next_cost:
            best["liquidityLimited"] = True
            best["fullySized"] = False
            best["feeNote"] += " Available depth constrained the budget-sized pair; remaining budget is not deployed."
    return add_fee_provenance(best) if best else None
