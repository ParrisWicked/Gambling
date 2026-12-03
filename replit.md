# Parlay NJ Arb Scanner

An observation-only Python arbitrage scanner with a private owner-only web dashboard for saved odds observations, payout math, scan history and quota. Clerk verifies sign-in; the configured owner's verified primary email is required for data access and manual scans.

## Run & Operate

- `pnpm --filter @workspace/api-server run dev` — run the API server (port 5000)
- `pnpm run typecheck` — full typecheck across all packages
- `pnpm run build` — typecheck + build all packages
- `pnpm --filter @workspace/api-spec run codegen` — regenerate API hooks and Zod schemas from the OpenAPI spec
- `pnpm --filter @workspace/db run push` — push DB schema changes (dev only)
- Required env: `DATABASE_URL` — Postgres connection string

## Stack

- pnpm workspaces, Node.js 24, TypeScript 5.9
- API: Express 5
- DB: PostgreSQL + Drizzle ORM
- Validation: Zod (`zod/v4`), `drizzle-zod`
- API codegen: Orval (from OpenAPI spec)
- Build: esbuild (CJS bundle)

## Where things live

- `parlay-nj-arb-scanner/`: Python scanner and SQLite source of truth; run tests with `cd parlay-nj-arb-scanner && python -m unittest discover -s tests -v`.
- `artifacts/parlay-dashboard/`: React frontend; public introduction at `/`, private scanner at `/dashboard`.
- `artifacts/api-server/src/routes/scanner.ts`: read-only Python subprocess bridge at `/api/scanner/dashboard`.
- `parlay-nj-arb-scanner/MANUAL_SCANS.md`: access-control integration contract, manual-scan safety limits, and offline test commands.
- `parlay-nj-arb-scanner/KALSHI.md`: public Kalshi API, supported market matching, fee/depth assumptions and hedge math. The private `/hedges` page uses saved comparisons; its calculator never requests provider data.
- `parlay-nj-arb-scanner/COMPARISON_SHEET.md`: private `/sheet` grid, saved full-quote snapshots, and owner-only XLSX/CSV exports with conditional settlement math.
- `parlay-nj-arb-scanner/LADDER_REVIEW.md`: bounded saved-depth simulation, current public fee specifications and conservative rounding reserve, versioned owner settlement evidence and locked Kalshi workbook edits.
- `parlay-nj-arb-scanner/BACKUPS.md`: verified SQLite backup, offline recovery, and explicit first-install/migration commands. Never initialize an empty replacement for a lost store.
- The single API supervises hourly verified backups to private Replit App Storage. All dated remote generations are retained; no automatic deletion or public download routes. Backups only run while the API is running; see `BACKUPS.md` for operator download/verification commands.
- `parlay-nj-arb-scanner/BACKUP_NOTIFICATIONS.md`: opt-in sanitized backup failure/recovery alerts and a standalone external API watchdog. Obtain explicit destination approval before enabling either sender; API children cannot report host downtime.
- `parlay-nj-arb-scanner/SPENDING.md`: shared spending ledger for every paid entry point; paid scans need an audited `python -m src.spending reconcile` first (and again after restores or uncertain requests).
- `parlay-nj-arb-scanner/POSITIONS_LEDGER.md`: manual positions, append-only corrections, statement-based account setup, CSV import and tax-preparation exports.
- Run a paid scan explicitly with `cd parlay-nj-arb-scanner && python src/arb_alert_bot.py --once --no-alerts`. Never run live scans merely to refresh or render the UI.
- Relative runtime database and lock paths resolve from the scanner project directory. Do not replace SQLite with PostgreSQL.
- Existing installations upgrade offline with `cd parlay-nj-arb-scanner && python -m src.store_backup migrate` (no odds requests). Normal scanner startup requires an initialized existing store.

## Architecture decisions

_Populate as you build — non-obvious choices a reader couldn't infer from the code (3-5 bullets)._

## Product

- No wagers, sportsbook account automation, or automatic paid scans from the dashboard.
- Save opportunities independently from webhook delivery. Never describe historic quotes as current; unknown timestamps remain unverified.
- “Matched betting” here means hedging across sportsbooks and prediction markets, not bonus conversion. Kalshi is public-data-only; never add order execution or treat unmatched settlement rules as verified arbitrage.
- Owner access is configured with `SCANNER_OWNER_EMAIL`; never grant permission from browser flags or first-user registration. SQLite persistence still requires a single persistent shared local store.

## User preferences

- Choose the best option yourself instead of asking, and let queued tasks start automatically.
- The user wants ongoing and future task work to use Free mode, not Power or Max.

## Gotchas

_Populate as you build — sharp edges, "always run X before Y" rules._

## Pointers

- See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details
