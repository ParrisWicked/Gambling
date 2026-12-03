"""Decimal payout estimates for a sportsbook bet plus an opposite binary contract.

No execution, portfolio access, API calls, or claim that settlement rules match.
"""

from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from .kalshi import number

CENT = Decimal("0.01")
MAX_CONTRACTS = 10000


def ceil_cent(value):
    return value.quantize(CENT, rounding=ROUND_CEILING)


def decimal_odds(american):
    val = number(american)
    if val != val.to_integral_value() or val == 0 or abs(val) > 100000:
        raise ValueError("Use nonzero integer American odds up to +/-100000.")
    return 1 + (val / 100 if val > 0 else 100 / abs(val))


def parameters(american, ask, available, multiplier):
    dec, price, fee_multiplier = decimal_odds(american), number(ask), number(multiplier)
    depth = number(available)
    if not 0 < price < 1 or not 0 <= fee_multiplier <= 10:
        raise ValueError("Invalid contract price or unsupported fee multiplier.")
    if depth != depth.to_integral_value() or depth < 1:
        raise ValueError("No whole-contract liquidity.")
    return dec, price, min(int(depth), MAX_CONTRACTS), fee_multiplier


def amounts(stake, dec, n, ask, multiplier):
    # Conservative reserve: round purchase cost AND taker fee upward to cents.
    # The exchange may round more finely. Never understate either debit.
    cost = ceil_cent(ask * n)
    fee = ceil_cent(Decimal("0.07") * multiplier * n * ask * (1 - ask))
    outlay = stake + cost + fee
    book_net = (stake * dec - outlay).quantize(CENT, rounding=ROUND_FLOOR)
    contract_net = (Decimal(n) - outlay).quantize(CENT, rounding=ROUND_FLOOR)
    minimum = min(book_net, contract_net)
    return {
        "sportsbookStake": float(stake), "contracts": n, "contractPrice": float(ask),
        "contractCost": float(cost), "feeEstimate": float(fee),
        "hedgeOutlay": float(cost + fee), "totalOutlay": float(outlay),
        "netIfSportsbookWins": float(book_net), "netIfKalshiWins": float(contract_net),
        "minProfit": float(minimum),
        "roiPct": float((minimum / outlay * 100).quantize(CENT, rounding=ROUND_FLOOR)),
        "unhedgedWorstCase": float(-stake),
        "liquidityLimited": False,
    }


def hedge_existing(stake, american, ask, available, multiplier):
    stake = number(stake)
    if not Decimal("0.01") <= stake <= 100000 or stake != stake.quantize(CENT):
        raise ValueError("Sportsbook stake must be $0.01–$100,000 with at most two decimals.")
    dec, price, depth, mult = parameters(american, ask, available, multiplier)
    ideal = stake * dec  # $1 contract payout balances sportsbook gross payout.
    candidates = {max(1, min(depth, int(ideal))), max(1, min(depth, int(ideal) + 1))}
    result = max(
        (amounts(stake, dec, n, price, mult) for n in candidates),
        key=lambda row: (row["minProfit"], -row["hedgeOutlay"]),
    )
    result["liquidityLimited"] = ideal > depth
    result["improvesWorstCase"] = result["minProfit"] > -float(stake)
    return result


def optimize_new_pair(budget, american, ask, available, multiplier, step=1):
    budget, step = number(budget), number(step)
    if not 1 <= budget <= 10000 or not Decimal("0.01") <= step <= budget:
        raise ValueError("Invalid comparison budget or stake rounding step.")
    dec, price, depth, mult = parameters(american, ask, available, multiplier)
    limit = min(depth, int(budget / price))
    best = None
    for n in range(1, limit + 1):
        ideal = Decimal(n) / dec / step
        for units in {ideal.to_integral_value(rounding=ROUND_FLOOR),
                      ideal.to_integral_value(rounding=ROUND_CEILING)}:
            stake = (units * step).quantize(CENT, rounding=ROUND_HALF_UP)
            if stake < step:
                continue
            row = amounts(stake, dec, n, price, mult)
            if row["totalOutlay"] > float(budget):
                continue
            if best is None or (row["minProfit"], row["roiPct"]) > (best["minProfit"], best["roiPct"]):
                best = row
    if best is not None:
        best["liquidityLimited"] = depth < int(budget / (price + 1 / dec))
    return best
