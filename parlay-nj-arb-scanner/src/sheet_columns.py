"""Single column contract used by the on-screen grid and both export formats."""

BOOKS = ("draftkings", "fanduel", "betmgm", "caesars")
LABELS = ("DraftKings", "FanDuel", "BetMGM", "Caesars")


def columns():
    result = []

    def add(key, label, group, fmt="text", editable=False):
        result.append(dict(key=key, label=label, group=group, format=fmt, editable=editable))

    for key, label in (
        ("matchupMarket", "Matchup / Market"), ("captured", "Captured (UTC)"),
        ("sport", "Sport"), ("start", "Start Time (UTC)"), ("market", "Market"),
        ("freshness", "Freshness"), ("badges", "Snapshot / Review Badges"),
        ("settlement", "Settlement Note"),
    ):
        add(key, label, "Event & Timing")
    add("sideA", "Event Side A", "NJ Sportsbooks")
    add("sideB", "Event Side B", "NJ Sportsbooks")
    for book, label in zip(BOOKS, LABELS):
        for side in ("a", "b"):
            for suffix, title, fmt in (
                ("american", "American", "number"), ("decimal", "Decimal", "decimal"),
                ("implied", "Implied Probability", "percent"),
                ("stake", "Selected Rounded Stake ($)", "currency"),
            ):
                add(f"{book}_{side}_{suffix}", f"{label} {side.upper()} {title}", "NJ Sportsbooks", fmt)
    add("bestPair", "Best Book-vs-Book Cash Arb Pair", "NJ Sportsbooks")
    for side in ("a", "b"):
        for suffix, title, fmt in (
            ("book", "Platform", "text"), ("pick", "Pick", "text"), ("decimal", "Decimal Odds", "decimal"),
            ("stake", "Book Stake ($)", "currency"),
        ):
            add(f"leg_{side}_{suffix}", f"Leg {side.upper()} {title}", "NJ Sportsbooks",
                fmt, suffix == "stake")
    for key, label, fmt, edit in (
        ("ticker", "Kalshi Ticker", "text", False),
        ("contractSide", "Side (YES/NO)", "text", False),
        ("bestBidCents", "Best Bid (¢)", "decimal", False),
        ("vwapCents", "Buy VWAP (¢) • Saved Available Levels", "decimal", False),
        ("depth", "Available Depth (Contracts)", "number", False),
        ("contracts", "Target Contracts", "number", True),
        ("feeFactor", "Taker Fee Factor", "decimal", False),
        ("feeMultiplier", "Taker Fee Multiplier", "decimal", False),
        ("contractCost", "Contract Cost ($)", "currency", False),
        ("fee", "Estimated Taker Fee ($)", "currency", False),
        ("requestedContracts", "Requested Contracts", "number", False),
        ("filledContracts", "Filled Contracts (Simulation)", "number", False),
        ("unfilledContracts", "Unfilled Contracts", "number", False),
        ("slippageCents", "Slippage From Best Ask (¢)", "decimal", False),
        ("modelFee", "Unrounded Per-price Model Fee ($)", "decimal", False),
        ("feeEvidence", "Fee Model / Reserve Assumptions", "text", False),
        ("feeSpecWarning", "Official Fee Specification Review", "text", False),
        ("ladderEvidence", "Saved Ask Ladder Evidence", "text", False),
        ("allocations", "Per-level Fill Allocations", "text", False),
        ("coverageWarning", "Original Scan Coverage", "text", False),
        ("researchState", "Settlement Review State", "text", False),
        ("evidenceVersion", "Source Evidence Version", "text", False),
        ("reviewEvidence", "Owner Settlement Checklist", "text", False),
        ("riskAudit", "Push / Void Scenario Audit", "text", False),
        ("riskMin", "Stress Scenario Min ($)", "currency", False),
    ):
        add(key, label, "Kalshi Prediction Market Leg", fmt, edit)
    for key, label, fmt in (
        ("totalOutlay", "Total Outlay ($)", "currency"),
        ("netA", "Net If Leg A / Book Wins ($)", "currency"),
        ("netB", "Net If Leg B / Kalshi Wins ($)", "currency"),
        ("minNet", "Conditional Min Net ($)*", "currency"),
        ("roi", "ROI %", "percent"),
    ):
        add(key, label, "Outcome & P&L Audit", fmt)
    return result
