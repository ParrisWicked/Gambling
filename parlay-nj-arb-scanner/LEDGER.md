# Positions & Ledger

This is an owner-entered USD record, not live synchronization, verified provider
balances, a trade executor, a filed return, or a definitive tax determination.
Research opportunities never become actual fills automatically.

## Operator checklist

1. Obtain dated account statements, fill confirmations, settlement notices and fee
   schedules directly from each sportsbook and prediction market.
2. Create each account and explicitly enter its opening cash, including zero,
   as of a timezone-aware timestamp. Leave it unknown if not established. Do not
   infer funds from quotes, deposits at another account, or a hypothetical bankroll.
3. Enter/import actual fills and actual fees. Use statement transaction IDs as
   external references. Assign the same hedge-group reference to related real
   fills across accounts; linkage is not proof their settlement rules match.
4. Preview CSV imports and compare every row with the original statement before
   confirming. Retain originals outside the app and record evidence references.
5. Reconcile available cash and remaining committed basis against statements.
   Set the statement date/evidence and mark records complete only after reviewing
   all deposits, withdrawals, fills, fees and settlements. All balances remain
   owner-reported and unverified even when marked complete.
6. Settle using actual proceeds (including returned stake), released cost basis
   and actual fees. Partial means a portion of basis is resolved; the remainder
   stays committed. Correct mistakes by reversing dependent settlements first,
   then the fill if necessary, and posting corrected entries with a reason.
7. Select an explicit tax year and IANA timezone. Review unknown categories with a
   qualified tax professional; retain statements, evidence, exported correction
   trail and copies of every prepared report. Have the professional approve legal
   treatment, timing, loss limitations and filing before submitting anything.

## API command contract

`GET /api/scanner/ledger` and `POST /api/scanner/ledger` require the existing
verified owner. POST accepts `{action,idempotencyKey,data}`. Reuse a UUID key
when retrying the same operation; changing its contents is rejected. All money
fields below are **integer USD cents**, never floats. Dates require an offset
or `Z`. All text is bounded. Commands are atomic and actor/time are server-owned.
Success is `{result: {...}}`; refresh the generated ledger query afterward.
Errors expose a bounded validation message, never raw storage errors.

Actions:

- `account`: `name,platform` (`sportsbook` or `prediction_market`),
  `openingCents` (integer >=0 or null for unknown), `occurredAt,evidence`.
  Returns `id`. Explicit zero creates an opening entry.
- `account_update`: `accountId,name,complete` (boolean), `statementAt` (ISO or
  blank), `evidence,maxPositionCents,maxExposureCents` (positive integer or null),
  `limitMode` (`warn` or `block`). Completeness requires dated evidence and known
  opening balance. Settings changes are retained as append-only versions.
- `post`: a transaction object, described below; returns `id,warnings`.
- `draft_save`: `id` (omit for new), `version` (0 for new), `entry` (transaction
  object, may be incomplete). Returns `id,version`. Edit needs current version.
- `draft_delete` / `draft_post`: `id,version`. Deletes only unposted drafts.
  Posting atomically removes the draft and validates the actual transaction.
- `reverse`: `entryId,occurredAt,note,evidence`. Appends an exact signed reversal.
  A fill cannot be reversed until its active settlements have been reversed.
  Reversals cannot themselves be reversed. Post a replacement if needed.
- `classify`: `entryId,category,reviewed` (boolean), `evidence,note`.
  Appends category-review history. Blank category or unreviewed stays unknown.
- `import_preview`: `csv` (UTF-8 text, <=60KB, <=200 rows). Returns
  `id,rows,duplicates,warnings`; retains frozen normalized preview in `imports`
  (`data.rows`, `data.duplicates`, `data.warnings`, `data.status`).
- `import_confirm`: `id`. Posts frozen preview atomically, revalidates current
  state; previously imported identical references skip, conflicting ones fail.
- `allocation_check`: `allocations: [{accountId,amountCents}]`. Aggregates each
  account's requested modeled outlay and checks recorded cash, completeness,
  position and exposure limits. Returns `allowed,warnings`. Missing funds or
  incomplete data always blocks; configured limit violations warn or block.
  This does not reserve funds, create fills or imply executable prices.

Transaction fields:

- `accountId,kind,occurredAt,externalRef,evidence,note`
- `kind`: `deposit`, `withdrawal`, `fee`, `adjustment`, `sportsbook_bet`,
  `kalshi_fill`, `settlement`.
- `amountCents`: positive cash amount/stake/fill cost; signed nonzero cash
  correction for `adjustment`. No effect for settlement; omit or use zero.
- `feeCents`: >=0, only on actual fills and settlements (default 0).
- `label`: required for fills, an actual instrument/selection description.
- `groupId`: optional owner hedge link; `contracts`: required positive whole
  count for Kalshi fills (actual total cost is entered, not inferred).
- `positionId`: the fill entry ID for a settlement; account must match.
- `basisCents`: cost basis being resolved; `proceedsCents`: actual received
  proceeds **including returned principal**.
- `outcome`: `win`,`loss`,`push`,`void`,`partial`. Nonpartial resolves all
  remaining basis; push/void returns basis, loss has zero proceeds, win exceeds
  basis. Partial accepts explicit basis and proceeds without guessing outcomes.
- `category,categoryReviewed`: optional initial user-reviewed tax annotation.
  Unknown/unreviewed never becomes a legal classification by inference.

CSV uses these exact camelCase headers. Required headers:
`accountId,kind,occurredAt,externalRef`; include relevant transaction fields
above. Use **integer cents** (10025 = $100.25), not formatted currency or
floating-point dollars. Nonempty externalRef required per row. All references
remain reserved after reversal. Duplicate rows cannot create another fill.
Rows can settle existing position IDs; for new imported fills, confirm their
import first and use the posted IDs in a subsequent settlement import.

Example header (suitable as a template, with no invented transactions):

```csv
accountId,kind,occurredAt,externalRef,amountCents,feeCents,label,groupId,contracts,positionId,basisCents,proceedsCents,outcome,evidence,note,category,categoryReviewed
```

## Reporting assumptions and recovery

`GET /api/export/ledger?year=2026&timezone=America%2FNew_York&format=csv`
(or `xlsx`) is owner-only. Python selects entries by occurrence timestamp in
the requested timezone, with no netting across platforms or tax categories.
Cash corrections and principal are not classified as winnings. Realized P&L is
proceeds minus released basis minus actual fees; fill fees are expensed on the
fill date. Gross winnings/losses exclude fees; returned principal is the smaller
of proceeds and released basis. All reversals are signed on their effective
correction date, so cross-year corrections require adviser review. Open basis
is not a realized loss. Classification reviews use their latest recorded state
as of export generation, with full review history supplied in XLSX.

SQLite remains the only source of truth. Offline additive migration creates no
financial funds and no provider requests. Verified backups fingerprint every
table, including accounts, postings, drafts, category history, settings versions,
import receipts and idempotency receipts. Isolated restoration retains the
journal and enforces the existing 24-hour scan hold and spending reconciliation.
