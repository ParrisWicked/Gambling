# Positions & Ledger operator guide

The private `/positions` page records transactions you enter or import. It does
not log into a sportsbook or exchange, read balances, place orders, or turn a
scanner quote into a fill. Enter actual fills from statements or receipts.

## Before entering records

1. Stop scanner/API workers before an offline migration or restore.
2. Keep a verified SQLite backup. For an existing store, run
   `python -m src.store_backup migrate` from this folder before opening the new
   Positions page. The migration adds ledger tables and preserves existing
   observations, scan controls, and backups.
3. Collect account statements, bet confirmations, exchange fills, fee records,
   deposits, withdrawals, and settlement evidence for the period you need.
4. Add one account per sportsbook, exchange, or cash account. Enter the opening
   cash explicitly from a statement; the app never invents a starting balance.
   Mark the opening amount checked only if you compared it with the statement.

Balances are manually maintained. “Statement checked” refers only to the
opening amount entered at account creation; it is not a live or current balance
verification. Current cash, open committed funds, and total recorded funds are
separate values. Configured exposure limits are checked when posting a draft.

## Record and settle actual positions

- Save a sportsbook bet or Kalshi fill as a draft; drafts do not affect cash.
- Confirm account, actual stake/cost, fees, placement time, event/selection,
  statement reference, tax category, and any optional shared hedge group ID.
- Post the draft only after checking the entry. Posting reduces recorded cash
  by stake and fee and reserves exposure.
- Reconcile only from actual settlement evidence. Enter a gross payout that
  includes returned principal. A win must exceed stake; push/void must return
  stake; use partial when the return does not match a full win/loss/push/void.
  Fees stay separate. The ledger does not decide who won or how a market
  should settle.
- Deposits, withdrawals, and fees are separately dated cash entries. A
  withdrawal or fee cannot make recorded cash negative.
- Correct a posted cash entry by appending its reversal with a correction note.
  Reversing a position-related entry reverses every cash entry for that
  position together, including stake, fee and settlement. Never rewrite or
  delete the original audit record. A correction adjustment is available for
  statement differences such as an incorrect opening amount; include a note
  and evidence reference.

## CSV imports

Use a UTF-8 CSV no larger than 1 MB. Preview validates every row before any
import. All accepted rows become **drafts**; review and post them individually.
The `account_id` must be copied from the account card.

Required headers:

```csv
account_id,kind,placed_at,stake_cents
```

Optional headers:

```text
fee_cents,event,market,selection,external_ref,tax_category,tax_reviewed,evidence_ref
```

`kind` is `sportsbook_bet` or `kalshi_fill`; amounts are integer cents, not
dollar decimals. Include a stable `external_ref` (for example the book's
confirmation number) so repeated imports are idempotent. Without one, the row
content is used to identify a repeated import. Invalid rows block confirmation.

## Tax-preparation exports

Choose the tax year and an IANA timezone (for example `America/New_York`).
CSV and Excel downloads include actual position records and separate cash-flow
entries. Dates are grouped into the selected calendar year after conversion to
that timezone. Position rows show gross payout/proceeds including returned
principal, stake/cost basis, gross winnings or losses before fees, fees, and
the user-entered tax category and review flag. Unknown stays unknown. Cash-flow
rows are provided separately and are not automatically classified as taxable
income.

These are preparation records, not tax advice, a definitive tax classification,
or a filed return. Reconcile against full statements and have a qualified tax
professional review the treatment before filing. Keep original statements and
supporting evidence; the ledger stores only the references you enter and does
not attach or verify statements.

## How calculations are defined

- **Recorded cash:** opening balance plus signed ledger cash movements.
- **Committed:** stake plus fee for positions currently marked open.
- **Total recorded funds:** cash plus open committed amount.
- **Realized result:** settled gross payout minus stake minus fees.
- **Quoted opportunity P&L:** remains on research pages and is never included
  in ledger balances or realized results.

Amounts are stored as whole cents. No automatic account synchronization,
settlement inference, tax filing, or money movement is performed.
