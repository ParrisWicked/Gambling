# Kalshi comparisons and existing-bet hedges

## Observation only

The scanner reads Kalshi's **public, unauthenticated market-data API**. It has no
Kalshi keys, account integration, positions access, order endpoints, or execution
code. No trade or wager is placed. Discord alerts remain limited to the original
sportsbook scanner; Kalshi estimates are saved to the dashboard, never alerted.

Every cross-platform estimate requires manual settlement review. A positive
result is conditional on one of the two modeled outcomes winning and both
platforms settling as assumed. It is **not guaranteed or verified arbitrage**.
Read current odds, limits, orderbook depth, eligibility, fees, and full settlement
terms before relying on anything. Cancellations, fair-price settlement,
postponements, voids, pushes, overtime differences and execution risk can change
the result; these alternate states are not modeled.

## How data is collected

The next explicitly requested dashboard or CLI scan adds public Kalshi reads to
the existing ParlayAPI scan. The paid Parlay requests are unchanged. Normal
dashboard refreshes and hedge calculations only read SQLite and make no provider
requests. They consume no ParlayAPI credits.

```sh
# Save sportsbook opportunities and Kalshi comparisons, no Discord messages:
python src/arb_alert_bot.py --once --no-alerts

# Opt out of Kalshi reads for this pass:
python src/arb_alert_bot.py --once --no-alerts --skip-kalshi
```

Only NBA and NHL **pre-game game-winner** contracts are initially supported.
Sport/series, exact team-code pairs, US/Eastern game date, binary $1 payout, open
status, winner-rule wording and nonempty secondary rules must match. Unknown
teams, ambiguous same-team/date games, missing rules or unsupported fee types
fail closed. Contract tickers use the original scheduled date; rescheduled
games can therefore be skipped rather than guessed.

NFL ties and MLB doubleheaders need separate settlement/matching logic. Spreads,
totals, player props, live events, futures and multivariate contracts are not
compared. Sportsbook-only scanning for the existing four sports still works.

Discovery reads at most two pages of 1,000 markets per supported sport and at
most four matched orderbooks per sport, earliest event first. Limits are
displayed and truncation is logged as partial coverage; this is not an exhaustive
exchange-wide scan. Each GET has a four-second timeout; HTTP 429 retries once
after at most one second. Other failures are logged separately and do not stop
sportsbook result saving. There are no credential requests or automatic retries
of an entire scan.

## Matching and math

- A sportsbook bet on the Kalshi YES team is hedged with **NO**. A bet on the
  opposing team is hedged with **YES**, subject to manual rules review.
- Kalshi returns bids, not asks. To buy YES the modeled ask is `1 - NO bid`;
  to buy NO it is `1 - YES bid`. Last trades and displayed same-side bids are
  never used as executable purchase prices.
- Size is limited to whole contracts at the single best ask level. Fractional
  depth is floored. No larger fill, maker rebate, or price improvement is assumed.
  Sizing is additionally capped at 10,000 contracts per estimate.
- The scanner supports the series' reported `quadratic` and
  `quadratic_with_maker_fees` **taker** schedules. Raw fee:
  `0.07 × series_multiplier × contracts × ask × (1 - ask)`.
  Unsupported or missing fee metadata produces an error, never a zero-fee guess.
  Fee waivers are not assumed. Broker-specific, funding and withdrawal costs
  are not modeled.
- Purchase cost and estimated fee are each rounded **up to cents**, conservatively.
  Actual exchange rounding may be finer. Net payouts are rounded down to cents.
- New-pair sizing searches feasible whole contracts and adjacent rounded
  sportsbook stakes within the $100 total-outlay budget, choosing the largest
  minimum two-outcome net. It can use less than the budget. A positive minimum
  with at least 0.50% ROI is labeled **potential arb / review**; other estimates
  are hedges, not claims of profit.
- Existing-bet calculation uses the actual stake **and actual American odds**
  entered by the owner. If sportsbook decimal odds are `d`, a gross-balanced
  hedge needs about `stake × d` contracts. Adjacent integers (limited to saved
  depth) are compared after fees. It displays both outcomes and whether the
  minimum improves on losing the original stake without a hedge. A negative
  result is a possible loss, not arbitrage.

For stake `S`, decimal odds `d`, contracts `N`, contract cost `C`, and fee `F`:

```
Total outlay = S + C + F
Net if sportsbook wins = S*d - total outlay
Net if Kalshi wins     = N   - total outlay
```

## Saved prices and freshness

Market metadata `updated_time` is not a trading timestamp. REST responses can
lag the exchange. We record orderbook **receipt time**, not invented quote
freshness. A `snapshot` badge requires a receipt less than 30 seconds old and
an original sportsbook quote still within its freshness window; it never means
verified live exchange pricing. A started game or expired window is stale.
Unknown sportsbook timestamps remain unknown.

The dashboard retains up to 500 saved comparison rows and the last 20 Kalshi
scan entries. Original timestamps persist across reads. Calculations on old
snapshots are explicitly labeled; they do not refresh prices. Personal placed-bet
inputs and calculator results are not saved. Repeated identical quotes update one
observation; changes in prices, liquidity or fee multiplier create a new snapshot.
Schema 3 adds tables without replacing SQLite or deleting older results/limits.

## Official references

- [Public API quick start](https://docs.kalshi.com/getting_started/quick_start_market_data)
- [Orderbook and complementary ask pricing](https://docs.kalshi.com/getting_started/orderbook_responses)
- [Series metadata and fees](https://docs.kalshi.com/api-reference/market/get-series)
- [Fee schedule](https://kalshi.com/fee-schedule)
- [Fee formula and rounding](https://kalshi.com/docs/kalshi-fee-schedule.pdf)

Reviewed against the public documentation on December 2, 2026. Fees and product
rules can change; verify the current source.
