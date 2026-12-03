# Parlay NJ Arb Scanner

An observation-only, pre-game arbitrage scanner using ParlayAPI odds and a local SQLite database. It compares eligible New Jersey sportsbook quotes, calculates rounded stakes and post-rounding outcomes, deduplicates Discord alerts, and records scan, error, and quota information.

It also compares **NBA/NHL game-winner markets with Kalshi's public API**,
including fee-aware cross-platform estimates and an existing-bet hedge calculator.
See [Kalshi comparisons](KALSHI.md) for supported markets and limitations.

## Safety and scope

- This tool reports **potential** arbitrage only. It never places wagers, signs in to sportsbooks, or automates sportsbook accounts.
- Verify current odds, wager limits, eligibility, and each sportsbook's settlement rules before making any decision.
- Reported payout math assumes normal settlement in which one of two outcomes wins. Pushes, voids, cancellations, overtime differences, and other settlement rules are not modeled.
- The $100 stake is a target before rounding. Alerts show the actual rounded outlay and net result for each outcome; sportsbook limits and acceptance are not modeled.
- Unknown quote timestamps are never described as fresh. Stale quotes are excluded; unknown-age opportunities are labeled informational and shown in amber for manual verification.
- ParlayAPI's game-line timestamps are UTC ISO-8601 values. If a timestamp has no timezone marker, this scanner interprets it as UTC.
- API keys and Discord webhook URLs are read from environment variables and are not stored in the database.

## Requirements

- Python 3.10 or newer
- A ParlayAPI key for live scanning
- A Discord webhook URL if you want alerts

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

`.env.example` is documentation only; the program does not load `.env` files. Set values directly in the shell or your service environment.

macOS / Linux (bash or zsh):

```bash
export PARLAY_API_KEY="your_parlay_api_key_here"
export DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/your_webhook_id/your_token"
export ARB_DB_PATH="arb_scanner.db"
export ARB_LOCK_PATH="arb_scanner.lock"
```

Windows PowerShell:

```powershell
$env:PARLAY_API_KEY="your_parlay_api_key_here"
$env:DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/your_webhook_id/your_token"
$env:ARB_DB_PATH="arb_scanner.db"
$env:ARB_LOCK_PATH="arb_scanner.lock"
```

`PARLAY_API_KEY` is required for a scan. `DISCORD_WEBHOOK_URL` is optional; without it, potential opportunities are not marked as alerted, so a later scan can alert if a webhook is configured. The alert fingerprint identifies the event, market, line, sides, and books—not the current prices—so the scanner suppresses unchanged opportunities and re-alerts when the estimated ROI improves enough or the deduplication window expires.

## Run

For a first installation, explicitly create an empty store with
`python -m src.store_backup initialize --confirm-empty-history`. For an existing
installation, use `python -m src.store_backup migrate` instead. Neither command
requests odds. Never initialize to recover a lost database; use the verified
restore procedure in [BACKUPS.md](BACKUPS.md).

Run one pre-game scan:

```bash
python src/arb_alert_bot.py --once
```

Run continuously, scanning every 20 minutes:

```bash
python src/arb_alert_bot.py --interval-minutes 20
```

## Actual positions and tax preparation

The private dashboard's **Positions** page records manually entered sportsbook
bets, exchange fills, cash movements, and settlements separately from scanner
quotes. It does not connect to accounts or place orders. Existing stores need
the offline `python -m src.store_backup migrate` before this page is available.
See [POSITIONS_LEDGER.md](POSITIONS_LEDGER.md) for statement-based setup,
corrections, CSV import, tax-preparation CSV/XLSX exports, and review limits.

The scanner uses ParlayAPI's default request behavior, which excludes in-progress events, and also ignores events without a valid future start time. It scans moneyline and spread markets for DraftKings, FanDuel, BetMGM, and Caesars.

## Tests

The test suite uses synthetic odds and temporary SQLite databases. It does not call ParlayAPI, Kalshi, or send Discord messages.

```bash
python -m unittest discover -s tests -v
```

## Local data

SQLite stores schema version, canonical opportunity fingerprints, alert history, and per-sport scan results including API quota values when supplied by the SDK. The database and PID lock are local runtime files and are ignored by Git.

## Web dashboard

The Parlay dashboard in this project reads this same SQLite database. It shows
saved opportunities (including undelivered ones), each leg's odds and stake,
estimated post-rounding outcomes, quote status, scan history, errors, and quota.
The owner may explicitly confirm a bounded manual scan; page loads and refreshes
never initiate one. It never places a wager or trade, sends dashboard-triggered
Discord alerts, or reveals keys.
Refreshing the dashboard reads stored data only and uses no ParlayAPI credits.

From the project root, save a new scan without sending Discord alerts:

```bash
cd parlay-nj-arb-scanner
python src/arb_alert_bot.py --once --no-alerts
```

This command does use your ParlayAPI allowance. No scheduled scanning is enabled
by the dashboard. Prior tests run with temporary databases are not retained and
are not shown as saved results.

Relative `ARB_DB_PATH` and `ARB_LOCK_PATH` values are resolved from the
`parlay-nj-arb-scanner` directory, regardless of where the process starts.
Absolute paths are also accepted. Both the scanner and dashboard must use the
same `ARB_DB_PATH`. Schema version 2 adds an observations table and version 3 adds
Kalshi comparison snapshots and scan logs, without deleting older history or
manual-scan limits. Version 2 remains readable before the next scan migrates it.
Version 4 includes the dashboard attempt ledger and recovery safeguards in the
shared schema alongside Kalshi history; missing current-schema history/limit
tables fail closed. Older supported stores can be upgraded offline with
`python -m src.store_backup migrate`, without requesting odds.
Normal startup requires an existing initialized store. See [BACKUPS.md](BACKUPS.md)
for verified snapshots, offline recovery, and the persisted 24-hour recovery hold.

Saved prices are snapshots, not continuously updated live lines. The dashboard
computes expiration from the original quote timestamps, and marks started
events as stale. Unknown timestamps remain unverified. The display retains
the 500 most recently observed unique opportunities and the 200 most recent
scan entries; summary counts cover all recorded scans (repeated events and
opportunities may be counted again on subsequent scans). Quota values are the
latest API-reported account counters, not a sum of per-scan costs.

The dashboard uses owner-only sign-in; see [manual scan access](MANUAL_SCANS.md).
Configure durable local storage before publishing. SQLite remains the source of
truth—this dashboard does not convert or replace the scanner database.

## Spending limits

Saved Kalshi depth simulation, conservative fees, settlement review and export
limitations are documented in [LADDER_REVIEW.md](LADDER_REVIEW.md).

Every paid scan (dashboard, `--once`, continuous) shares a monthly request/credit budget and per-request checks. There is no local cooldown or daily scan-count cap. Before the first paid scan, record your verified provider usage with `python -m src.spending reconcile`. See `SPENDING.md`.
