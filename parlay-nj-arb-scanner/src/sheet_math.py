"""Cent-based, settlement-conditional sheet accounting."""

from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP


def audit(values, kind):
    """Recalculate from displayed leg inputs. Never combine independent bets."""
    if kind == "market":
        return
    d = lambda key, default=0: Decimal(str(values.get(key) if values.get(key) is not None else default))
    cents = lambda val: float(val.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))
    outlay = d("leg_a_stake") + d("leg_b_stake") + d("contractCost") + d("fee")
    net_a = (d("leg_a_stake") * d("leg_a_decimal", 1) - outlay).quantize(Decimal(".01"), rounding=ROUND_FLOOR)
    gross_b = d("contracts") if kind == "kalshi" else d("leg_b_stake") * d("leg_b_decimal", 1)
    net_b = (gross_b - outlay).quantize(Decimal(".01"), rounding=ROUND_FLOOR)
    minimum = min(net_a, net_b)
    values.update(totalOutlay=cents(outlay), netA=float(net_a), netB=float(net_b),
                  minNet=float(minimum), roi=float(minimum / outlay) if outlay else None)
