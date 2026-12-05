# Saved-depth research and owner settlement review

This is research software, not order execution or a profit guarantee. It only
compares supported pregame NBA/NHL game-winner snapshots.

## Capture and sizing

Explicit scanner runs request at most four public orderbooks per sport, with
`depth=100`. Kalshi returns ascending bids: buying YES consumes the complement
of NO bids, and buying NO consumes the complement of YES bids. Executable asks
are sorted cheapest first. Whole-contract quantities are floored at each price.
Duplicate prices retain the smaller size, not their sum. Malformed levels and
responses reaching the 100-level cap mark depth incomplete.

The calculator consumes saved levels only. It reports requested, simulated filled
and unfilled contracts, allocations, cost, VWAP and slippage from the best ask.
Missing depth is not assumed to exist at the last price. New-pair optimization
maximizes the two-outcome minimum within the budget and stake step over the
available saved ladder. Existing-bet sizing targets the sportsbook gross payout,
up to the explicit 10,000-contract safety bound; larger needs remain partial.
What-if requested contracts override the target, not the saved liquidity.

Saved receipt timestamps are not exchange price-update timestamps. Naive,
unknown and implausibly future timestamps never prove freshness. Freshness is
rechecked on reads/calculation, including the sportsbook quote and game start.
Old snapshots are never enriched with newer book quotes or reconstructed ladders.

## Verified fee specifications

Public official sources checked on **2026-12-03**, without requesting market data:

- https://docs.kalshi.com/api-reference/market/get-market-orderbook
  — opposite bids, ordering, depth 0/all or 1–100, fixed-point counts.
- https://kalshi.com/docs/kalshi-fee-schedule.pdf
  — general taker model `0.07 × multiplier × contracts × price × (1-price)`;
  the fetched schedule labels its effective date July 7, 2026.
- https://kalshi.com/fee-schedule — current series overrides and scheduled changes.
- https://docs.kalshi.com/getting_started/fee_rounding
  — micro-dollar trade-fee ceiling; direct-member balance precision $0.0001,
  non-direct $0.01; per-order rounding accumulator and capped rebates.

Only `quadratic` and `quadratic_with_maker_fees` taker schedules with a finite
multiplier 0–10 are supported. The explicit scan captures the series schedule.
Unsupported schedules fail closed. No maker or FCM-specific surcharges are
inferred. The owner must verify their account's current fee terms.

The calculator records the verified specification version and check date. It
raises a research warning after 90 days without another review (review due
2027-03-03 for this check). A manual documentation comparison is offline and
requires an explicit `--approve-check` after reviewing the official sources:

```sh
python -m src.fee_spec_review --document path/to/reviewed-fee-rules.json --approve-check
```

The comparison checks the manually extracted fee-rule facts against
`fee_spec_baseline.json`. A difference is recorded as `changed` and shown in
Hedges, Sheet View and exports. It does not update or accept a new fee model;
the current and historical calculations retain their existing assumptions.
Without `--approve-check`, no check is recorded. No background polling or
market-data request is performed by this review command.

`modelFee` sums the quadratic model **at each consumed price**, never at VWAP.
`feeEstimate` used in payout arithmetic is a conservative reserve, not an exact
exchange debit: for each consumed level, round the model for a 0.01-contract fill
up to $0.000001, multiply by the number of such fill units, add a $0.01 balance
rounding allowance, sum levels and round the reserve up to cents. This bounds
unknown fill fragmentation without assuming rebates or account precision.
Purchase cost is separately rounded up to cents. Actual charged fees may be
lower, and must be checked against actual fills. Per-level unrounded model-fee
evidence is retained. Legacy single-level records keep their original estimates
and limitations rather than claiming a newly captured ladder.

## Settlement checklist

The owner records a sportsbook HTTPS source, source terms, exact event/outcomes,
and how **both** platforms handle overtime, draw, push, void, cancellation and
postponement. Include rule differences and not-applicable explanations explicitly.
Evidence is limited to 6,000 characters per field and 24,000 combined characters.
Source links are evidence only; the app does not automatically fetch or interpret
their legal content.

Approval stores the verified owner's identity, server time and a hash of source
event/rule evidence. Changed source rules invalidate approval. Editing saved
checklist evidence or compatibility clears approval, even if approval was
submitted with the edit; save and approve again explicitly. Reviews belong to
their saved comparison and are not silently carried to later captures.

Candidate, owner-rules-reviewed, incompatible and hedge-only states do not assert
mathematical coverage of all settlements. The risk audit separately shows stress
cases including sportsbook push/void with exchange loss, exchange cost refunds
with sportsbook loss, both refunds with retained fees, and fair-price downside.
Manual approval never removes these losses or changes them into guaranteed profit.
Normal-outcome minimum and stress minimum are separate exported fields.

## Views and exports

Hedges and Sheet View use the same saved-ladder calculator. Sheet what-if results
remain separate from source rows. XLSX/CSV retain original ladder allocations,
coverage, review evidence/version and scenario assumptions. Kalshi XLSX rows are
locked historical snapshots: contract, stake and price edits require the app's
calculator; there is deliberately no nonlinear fee-at-VWAP formula. Protection
prevents ordinary accidental edits, not a determined user removing protection.
Cash-arb stake inputs remain editable with dependent payout formulas. CSV is
static evidence, not a recalculating workbook.

The dashboard comparison list is bounded by both 500 records and an 8 MiB
serialized evidence budget. It reports shown/total counts and an explicit
warning if either bound is reached. This does not delete history; Sheet View
supports selecting an event to inspect older evidence. A review draft belongs
only to its comparison: selecting another row remounts the editor, including
while a previous save is pending.

Schema upgrades add the settlement review table without deleting history.
Supported old backups restore through the additive migration and retain the
24-hour paid-scan recovery hold. An explicit owner review save can apply additive
migrations to an existing store; it cannot initialize a missing store. Alternatively migrate offline using
`python -m src.store_backup migrate`; no live scan is needed.

## Owner completion checklist

- Read and approve rule equivalence using both original sources.
- Verify current executable prices and available depth manually.
- Check balances on both platforms, stake/contract limits and account fees.
- Confirm actual fills, not just an order submission or snapshot simulation.
- Recheck partial coverage, stale quotes, unmatched outcomes and push/void risk.

The application never places orders, controls accounts or guarantees execution.

## Offline verification

From the scanner directory: `python -m unittest discover -s tests`.
From the workspace: `pnpm run typecheck`.
From `artifacts/api-server`: `node test.mjs`.
All new fixtures use temporary SQLite stores and fake providers.
