# Controlled dashboard scans

The dashboard requires Clerk sign-in. Only the configured owner's verified
primary email can read scanner data or run paid scans. Missing configuration,
unverified emails, anonymous sessions, and other signed-in users fail closed.
Do not grant access from request headers, body fields, browser flags, user
metadata, first-user registration, or the presence of `PARLAY_API_KEY`.

## Owner access

Set the non-secret `SCANNER_OWNER_EMAIL` environment variable to the owner's
email in the target environment. The owner signs in (or creates their account)
with that email and completes email verification. The server checks the
canonical Clerk user record on each scanner request, including the verified
primary-email status. There is no public self-enrollment into the owner role.

Development and production use separate Clerk accounts, but share the
configured owner email unless an environment-specific value is set.
Verify that the owner account has the same verified primary email in each
environment; do not copy user IDs or credentials between environments.

Clerk middleware runs before the server-only `scannerPrincipal` bridge and all
scanner routes. Anonymous submissions and data reads return 401; other
authenticated users get 403. Status reveals no job data to either. Web auth
uses same-origin session cookies, not browser-supplied user IDs or role flags.
The root page is a public introduction; private data is at `/dashboard` and the
other dashboard pages. Sign-out returns to the root and clears cached data.

## Safety policy

- Nothing runs on page load, polling, GET, refreshing saved data, or startup.
- Every **scan-start** POST needs `confirmCredits: true`, a UUID request ID, and
  `X-Scanner-Intent: manual-scan`; cross-origin browser submissions are rejected.
- Only one active dashboard attempt is allowed across API processes sharing
  this SQLite store. The scanner PID lock also excludes command-line scans.
- Limits are global for the shared API key: 15 minutes between attempt starts,
  three starts per rolling 24 hours. Failed and interrupted starts still count.
  Reusing a UUID never starts another job. Limits persist across server restarts.
- A detached bounded worker survives an API restart and saves status in the
  existing scanner SQLite database, in a separate additive table.
- The only scanner command is `python src/arb_alert_bot.py --once --no-alerts`.
  The worker also blanks the Discord webhook environment variable.
- A 180-second timeout kills the scanner subprocess. Partial saved results are
  retained. A dead worker is marked interrupted when status is next read.
- There is no continuous-scan route, alert toggle, arbitrary command/flags,
  background schedule, or wager capability.
- One attempt requests four sports with two markets each. The provider sets
  actual credit charges; these are scan-count limits, not a guaranteed credit
  spending cap. Shell scans do not count against the dashboard attempt quota.
- The scan also reads public NBA/NHL Kalshi market data, without trading
  credentials or orders; see [Kalshi scope and math](KALSHI.md).
- `/api/scanner/hedges/calculate` is a separate owner-only POST: it reads a saved
  snapshot and calculates entered stake/odds without provider calls, scan quota
  usage, or storing personal position inputs. It cannot initiate a scan.

Keep one scanner deployment with a shared persistent local SQLite file. Separate
machines with independent files do not share quota or locks. Do not deploy this
as independent replicas or assume temporary disk is durable.

## Backup and recovery

See [BACKUPS.md](BACKUPS.md) for the complete first-install, migration, backup,
verification, and offline restore commands. Snapshots include **all** SQLite
tables: observations, alert deduplication, scan/quota history, dashboard attempts,
and schema/recovery metadata. They are recovery files, not running replicas.

Normal scanner/manual-scan startup opens an **existing initialized store only**.
A missing store or damaged current-schema attempt ledger is an error, not a
reason to start with an empty history or a fresh quota. Upgrade an existing
store without requesting odds using `python -m src.store_backup migrate`.
An older store with no attempt ledger receives a conservative 24-hour dashboard
hold, because recent attempts cannot be proven absent.

Restores require all scanner/API processes stopped and explicit acknowledgement
that history returns to the snapshot date. A healthy existing target is saved
as a separate verified rescue snapshot before replacement. Queued/running
attempts become failed/interrupted, never restarted, and still count. Every
restore pauses dashboard scans for at least 24 hours to cover potentially
missing attempts made after the backup; restarting the server does not remove
this hold. Status reports zero attempts remaining and the hold expiry. Restoring
the same backup again starts a new 24-hour hold, never shortens an existing one,
and does not spend credits. Shell scans remain outside dashboard limits.

## Offline verification

```sh
cd parlay-nj-arb-scanner
python -m unittest discover -s tests -v
cd ..
pnpm --filter @workspace/api-server test
pnpm run typecheck
```

Tests mock the scan execution and use temporary SQLite stores; none request odds
or deliver Discord messages. An actual paid scan is intentionally not part of
verification.

For a full browser run, the test-only Python fixtures in
`artifacts/api-server/tests/offline-python` provide a no-network SDK substitute
and block Python sockets. Temporarily point development `PYTHONPATH` there and
use isolated `ARB_DB_PATH` and `ARB_LOCK_PATH` in a temporary directory whose name
starts `/tmp/parlay-manual-e2e.`. Confirm the API's status subprocess creates the
`offline-network-blocked` marker beside the temporary database before submitting
anything. Restore those environment variables and restart the API after the
test. Never leave the substitute enabled or mix test observations into the real
SQLite database.
