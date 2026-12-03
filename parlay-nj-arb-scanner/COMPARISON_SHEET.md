# Match Comparison Sheet

Open **Sheet View** in the private dashboard, or click a card in Opportunities,
Hedges or Overview. The chevron still expands its original detail panel.

The sheet preserves saved SQLite observations and offers separate unsaved ladder
what-if calculations and explicit owner settlement review. Opening it, filtering,
copying a row and downloading files do **not** request odds, spend provider credits,
send webhooks, place wagers or automate accounts.

## Coverage and interpretation

- **Selected event / All Scanned Matches** changes the saved-event scope. Filter
  pills narrow the displayed rows; click a column heading to sort. Click a row to
  focus its event and enable **Copy Row (TSV)**.
- The four grouped sections contain event/timing data; both sides' NJ book odds,
  implied probabilities and selected stakes; a Kalshi leg; and the payout audit.
  `A/B` in the raw book matrix identifies the named event sides. The separately
  labeled **audit legs** are the actual modeled cash/hedge positions.
- Schema 5 adds full allowed-book H2H/spread quote capture for **future confirmed
  scans**, including events without an arbitrage result. It cannot reconstruct
  quotes that older scanner versions never retained. Missing fields are blank,
  never invented or filled from a different capture time. Legacy cash
  opportunities without event identity have a separate `legacy:` selection key.
- Older full databases can be migrated offline with
  `python -m src.store_backup migrate`. No scan is needed for migration.
  Schema 4 verified backups remain recoverable; restore adds the new empty table
  after verifying the original backup, and still imposes the full recovery hold.
- All data is **HISTORICAL**, even if a saved timestamp is
  currently within the freshness window. Unknown timestamps are not fresh. A
  Kalshi REST receipt time does not prove when the exchange quote last changed;
  those rows are **UNKNOWN** (or **STALE** once expired). Settlement approval is
  recorded separately; changed source rules/checklist evidence invalidate it.
- New Kalshi captures show VWAP across the consumed available ladder, with
  requested/filled/unfilled counts, allocations, slippage and fee evidence.
  Legacy snapshots stay single-level. Coverage warnings, source/checklist
  evidence and push/void stress scenarios accompany each exchange row.
- The **Conditional Min Net ($)\*** label means only the minimum of the two
  modeled normal-settlement outcomes. It is **not an unconditional guarantee**:
  pushes, voids, cancellations, different settlement rules, book limits, fees
  and price movements can invalidate the comparison. Integer spreads carry a
  push-risk warning. Verify current odds, limits and rules manually.

## Excel and CSV downloads

Each expanded match detail and the sheet toolbar offer **Export Match (.xlsx)**
and **Export All (.xlsx)**, with CSV equivalents. Exports use the full saved
selection, **not** local filter pills or sorting. No event selection means match
exports are disabled. “All” means persisted observations, not every market the
provider might offer.

Excel contains three tabs:

1. `Match_Comparison`: grouped headings, frozen rows/left column, readable widths,
   monetary/percentage formats and green/red minimum-net/ROI formatting.
2. `Book_vs_Book_Arbs`: delivered-alert history from `seen_arbs`. Unalerted
   observations remain on the main comparison tab.
3. `Scan_Quota_Audit`: the **account-wide** `scan_runs` ledger, including on selected
   match exports, because scans are not event-specific. Credit counters should
   not be interpreted as a scan's incremental credit cost.

Yellow **cash-arb stake** cells remain editable with dependent payout formulas.
Kalshi workbook rows are protected static snapshot evidence. Use the app's Hedges
or Sheet View calculator to edit stake, odds or requested contracts; XLSX contract
costs/fees are not recalculated using an invalid quadratic formula at VWAP.
Outlay includes only the selected cash stakes plus contract cost and fees.
Net outcomes are conservatively floored to cents in both the grid and workbook;
this can be a penny below an older opportunity card's nearest-cent estimate.
Quote-matrix stake cells mirror the selected audit inputs. Other quoted books
are alternatives, not additional bets. Hypothetical calculations consume saved
available levels only. Larger/smaller allocations do not refresh liquidity
or validate execution or settlement. Original historical warnings remain.

CSV contains the same main comparison columns/values, without workbook formulas,
styles or extra tabs. CSV and TSV protect text cells from formula injection.
XLSX names, team names and rules are text, never executable formulas.

## Owner-only API

- `GET /api/scanner/sheet?eventId=optional`
- `GET /api/export/comparison.xlsx?eventId=optional`
- `GET /api/export/comparison.csv?eventId=optional`

All require the same verified owner access as the dashboard and return
`Cache-Control: no-store`. Filename:
`nj_arb_kalshi_comparison_YYYY-MM-DD.xlsx` (or `.csv`, UTC date).
No export files are persisted. Concurrent exports are bounded and oversized
snapshots fail explicitly; choose a selected event if the snapshot is too large.

## Offline verification

```bash
python -m unittest discover -s tests -v
```

From the workspace root:

```bash
pnpm --filter @workspace/api-server test
pnpm --filter @workspace/api-server run typecheck
pnpm --filter @workspace/parlay-dashboard run typecheck
```

Tests use synthetic quotes, temporary databases and mocked webhooks. They verify
matrix capture, exact leg totals, min-net accounting, legacy missing values,
staleness, read-only snapshots, migration/recovery holds, owner protection,
real workbook structure, formula dependencies after cash-stake edits, protection
against unsupported Kalshi workbook edits, and
CSV formula-injection handling. They do not call paid odds APIs.

See [LADDER_REVIEW.md](LADDER_REVIEW.md) for the fee reserve assumptions, official
sources, versioned owner review requirements and manual completion checklist.
