# Shared spending controls

Every paid ParlayAPI request — from the dashboard button, `--once`, or the
continuous `--interval-minutes` loop — goes through one SQLite authority
(`src/spending.py`). Restarting, switching entry points or reloading the
dashboard cannot reset it. Public Kalshi reads are free and keep their own
per-sport bounds.

## What is enforced

| Control | Setting (default) | Notes |
| --- | --- | --- |
| Cooldown between scan starts | `ARB_SCAN_COOLDOWN_SECONDS` (900) | Shared by all entry points. |
| Scans per rolling 24 hours | `ARB_SCAN_DAILY_LIMIT` (3) | Failed and blocked-mid-way scans still count. A continuous loop waits and retries without making requests. |
| Credits reserved per request | `ARB_PARLAY_CREDITS_PER_REQUEST` (2) | A scan reserves one request per sport and `max(ARB_SCAN_ESTIMATED_CREDITS, sports × this)` credits before starting. |
| Monthly ParlayAPI requests / credits | `ARB_PARLAY_MONTHLY_REQUEST_LIMIT` (120) / `ARB_PARLAY_MONTHLY_CREDIT_LIMIT` (240) | UTC calendar month. A scan is refused if its whole reservation would not fit. `0` disables paid scans. |
| Saved-balance reserve | `ARB_CREDIT_RESERVE`, `ARB_CREDIT_MAX_AGE_SECONDS` | Checked at admission and again before every request. |
| Future AI extraction | `ARB_GEMINI_MONTHLY_REQUEST_LIMIT`, `ARB_GEMINI_MONTHLY_TOKEN_LIMIT` (0) | Disabled. The reservation interface exists; no AI calls are made. |

Each request is written to the ledger as `in_flight` **before** the network
call and settled afterwards (no write transaction is held during I/O):

- Success records the provider's reported cost and remaining balance.
- An error or timeout is recorded as `failed`; its reserved credits still count,
  the rest of the scan stops, and the saved balance is treated as unverified.
- A process that dies mid-request leaves `uncertain` spending, which blocks the
  provider until you reconcile.
- The SDK keeps the previous response's quota after a failure; the guard clears
  it before every call so stale numbers are never recorded.

The dashboard worker does not get a second allowance: the API reserves the
scan, and the scanner process it launches *claims* that same reservation. Only
a process whose parent is the recorded worker can claim it, so there is no
bypass flag a shell user can pass. Unclaimed reservations expire after 60 s
without spending.

These are local estimates. They are **not** a cap on the provider's invoice and
do not see spending from other tools or keys. Set a hard limit with the
provider as well if they offer one.

## Choosing limits

1. Check your ParlayAPI plan's monthly allowance and per-request cost.
2. Set the monthly limits below your plan allowance, leaving room for anything
   else that uses the same key.
3. `ARB_PARLAY_CREDITS_PER_REQUEST` should be at least the highest cost you have
   seen for one odds request (2 markets → typically 2).
4. Continuous mode is bounded by the same daily limit; raise
   `ARB_SCAN_DAILY_LIMIT` deliberately if you want more frequent scans.

## Reconciliation (required before paid scans)

Paid scans are blocked until you record usage you have verified yourself:

- on first use after upgrading,
- after restoring any backup (older history cannot prove recent spending),
- after a request ends `uncertain`, or after a failure leaves the balance unverified.

Nothing ever queries your balance automatically. Steps:

1. Stop any running scanner, then run `python -m src.spending status`. This
   closes interrupted scans (their in-flight requests become uncertain) and
   prints `observeProviderUsageAfter`.
2. After that time, open the provider's usage page and note the requests and
   credits used this UTC month and the remaining balance, plus the exact time
   you read them.
3. Record it:

```bash
cd parlay-nj-arb-scanner
python -m src.spending reconcile --confirm \
  --observed-at 2026-12-02T15:04:00-05:00 \
  --requests-used 37 --credits-used 74 --remaining 926 \
  --evidence "ParlayAPI dashboard usage page"
```

The observation must be after the last recorded request or scan ended and in
the current UTC month. Each checkpoint is kept as an audit record. It replaces
the monthly totals and balance evidence only; cooldowns and rolling-day limits
are never reset.

`python -m src.spending status` prints the current budget and credit state
without making any provider request.
