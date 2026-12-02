# Parlay NJ Arb Scanner

An observation-only Python arbitrage scanner with a read-only web dashboard for saved odds observations, payout math, scan history and quota.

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
- `artifacts/parlay-dashboard/`: React frontend at `/`; reads saved data only.
- `artifacts/api-server/src/routes/scanner.ts`: read-only Python subprocess bridge at `/api/scanner/dashboard`.
- Run a paid scan explicitly with `cd parlay-nj-arb-scanner && python src/arb_alert_bot.py --once --no-alerts`. Never run live scans merely to refresh or render the UI.
- Relative runtime database and lock paths resolve from the scanner project directory. Do not replace SQLite with PostgreSQL.

## Architecture decisions

_Populate as you build — non-obvious choices a reader couldn't infer from the code (3-5 bullets)._

## Product

- No wagers, sportsbook account automation, or automatic paid scans from the dashboard.
- Save opportunities independently from webhook delivery. Never describe historic quotes as current; unknown timestamps remain unverified.
- Dashboard has no login. Before public publishing, add appropriate access controls and decide how SQLite will persist in that environment.

## User preferences

_Populate as you build — explicit user instructions worth remembering across sessions._

## Gotchas

_Populate as you build — sharp edges, "always run X before Y" rules._

## Pointers

- See the `pnpm-workspace` skill for workspace structure, TypeScript setup, and package details
