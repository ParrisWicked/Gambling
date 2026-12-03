# SQLite backup and restore

The scanner's one SQLite store is the source of truth. Do not replace it with
PostgreSQL or run independent scanner replicas. The API, scanner CLI and workers
must all use the same `ARB_DB_PATH` on one persistent local filesystem.
`ARB_LOCK_PATH` must also be shared by scanner processes.

These are operator-only shell commands, not HTTP routes or dashboard controls.
They use Python's standard library, never request odds, never deliver webhooks,
and never start/resume scan workers. Run from `parlay-nj-arb-scanner/`.
The optional `--database PATH` goes **before** the command; it overrides
`ARB_DB_PATH`. Relative `ARB_DB_PATH` values resolve from the scanner directory;
explicit `--database` and snapshot paths resolve from the working directory.

## Before running the updated scanner

For an **existing installation**, stop the API and scanner workers, preserve the
existing store directory (including any WAL/SHM files) offline, then upgrade:

```sh
python -m src.store_backup migrate
```

Migration is additive/transactional and makes no paid API calls. Existing jobs,
including failed/interrupted attempts, keep their IDs and start times. An older
store missing the dashboard attempt ledger gets a 24-hour safety hold instead
of an unearned fresh quota. Missing/damaged current-schema tables fail closed.
Read-only dashboard requests never migrate the store.
Schema version 4 combines recovery safeguards with the version 3 Kalshi
comparison snapshots and scan logs; both kinds of history are backed up together.

For a **genuinely new installation with no history to recover**, explicitly
initialize an empty store:

```sh
python -m src.store_backup initialize --confirm-empty-history
```

Initialization refuses to overwrite an existing file or abandoned SQLite
sidecars. **Never initialize a replacement when a deployment loses its store**:
doing so would explicitly discard both history and spending safeguards.
Restore a backup instead. Ordinary startup will no longer silently create a
missing database. A zero-byte or uninitialized runtime file also fails closed.

## Create a consistent backup

```sh
mkdir -p backups
python -m src.store_backup backup "backups/scanner-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
python -m src.store_backup verify backups/scanner-YYYYMMDDTHHMMSSZ.sqlite3
```

Replace the example filename with the file actually created. Backup is safe
while the updated application is running: SQLite's online backup API captures
committed data consistently, including WAL contents. **Do not use `cp` on a
running SQLite file**, or omit its WAL while copying.

A snapshot includes every table (also future additive tables and ID sequences),
schema version, observations, alert/dedup history, scan/quota history, and the
dashboard attempt ledger. It has embedded UTC creation time, row counts and
SHA-256 content fingerprints. Verification checks SQLite integrity, supported
schema, required tables, and all table fingerprints. Fingerprints detect
accidental changes; they are not signatures or protection against an attacker
who can rewrite the backup and its metadata.

The tool writes a private 0600 temporary file, verifies it, syncs it, and
publishes it atomically without overwriting an existing filename. A failed
backup does not publish a partial file. The JSON output shows snapshot time and
table counts for the operator's recovery record.

**A backup on the same temporary disk is not disaster recovery.** Copy completed
snapshots to your chosen secure durable storage outside the running deployment.
Keep multiple dated generations, including one known-good pre-upgrade snapshot.
Do not check private databases/backups into Git or package them in an app image.
The automated private App Storage integration below supplies external storage
and a backup schedule, but does not make the live hosting filesystem durable.
Choose a backup frequency based on acceptable loss of observations since the
last snapshot. Verify snapshots after copying them back from storage.

## Automated off-machine backups

The API starts and supervises `src.store_backup_remote schedule` on startup.
It takes an immediate snapshot, then another **every hour after a successful
backup** (retrying failures after five minutes). Set
`ARB_BACKUP_INTERVAL_SECONDS` to an integer between 300 and 86400 to change this.
This job only backs up the one configured `ARB_DB_PATH`; it never initializes,
restores, migrates, resumes workers, requests odds, or runs an independent replica.
A POSIX per-store backup lease prevents overlapping jobs. Do not delete its
`*.backup.lock` file. Snapshot creation uses the existing online SQLite backup
and complete verifier above, including committed WAL data.

**Storage:** Replit App Storage, under
`PRIVATE_OBJECT_DIR/scanner-backups/`. The bucket is private; snapshots are never
served by an HTTP route, assigned public ACLs, or stored in public asset paths.
The transport rejects overlap with `PUBLIC_OBJECT_SEARCH_PATHS`. App Storage
uses TLS in transit and server-side encryption at rest. Access uses the
Replit-managed sidecar identity: no service key files or signed URLs are logged.
Keep access to the app and its bucket restricted to trusted operators.
`PRIVATE_OBJECT_DIR` is provisioned by App Storage and must be available in the
runtime environment; storage failure does not fall back to local-only success.

Each completed local 0600 snapshot is verified again before upload. Remote
names contain UTC time and a random ID; create-only uploads cannot overwrite
an older generation. The job downloads each upload to a separate private
temporary file, compares its full-file SHA-256, and runs the SQLite verifier
again before uploading a companion `.verified.json` receipt. Receipts include
the object name, size, SHA-256, snapshot manifest and verification timestamp.
Only receipt-bearing snapshots count as completed backups. A failed job never
updates `backups/last-verified.json` or removes previous remote backups.
An interrupted upload can leave an unreferenced remote object; do not treat it
as verified. The local last-verified receipt is convenience metadata, **not**
proof that the scheduler is currently healthy.

**Retention:** all dated remote generations and receipts are retained
indefinitely. There is intentionally **no automatic deletion**, rolling
overwrite, or "latest" object; this protects the last known-good and pre-upgrade
snapshots even during repeated failures. Storage usage grows over time.
Any future pruning policy needs explicit operator approval, pinned pre-upgrade
generations, and a verified surviving recovery copy before deleting anything.
Temporary local upload/download files are removed after each completed/failed
attempt; they are not independent live stores.

**Runtime requirements:** one always-running API installation on the shared
local filesystem with a persistent store, Python, Node, the built API transport,
and private App Storage access. The hourly interval is not a platform scheduler:
it cannot run while the API is stopped/asleep or the machine is lost. Restart
takes a fresh immediate snapshot; failures never cause creation of an empty
replacement store. Configure an always-running hosting process if an hourly
recovery point is required. No hosting setting is changed by this integration.

### Operator commands and download drill

Build the API transport with `pnpm --filter @workspace/api-server run build`
from the workspace root (the normal API workflow already does this). From
`parlay-nj-arb-scanner/`:

```sh
# Extra verified backup without a paid scan:
python -m src.store_backup_remote once
# List receipt-bearing names in private storage, oldest first:
python -m src.store_backup_remote list
# Use an actual name returned above, never the literal example:
python -m src.store_backup_remote download scanner-YYYYMMDDTHHMMSSffffffZ-ID.sqlite3 \
  backups/offline-drill.sqlite3
python -m src.store_backup verify backups/offline-drill.sqlite3
```

Download checks the remote receipt, SHA-256, size, and embedded table manifest
before atomically publishing a new owner-only local file. It refuses existing
destinations and the configured live store path, **even when that store is
missing**. It does not call `restore`. Downloaded files stay historic snapshots,
not replicas to run scanners against. The final `verify` command is entirely
offline and makes no network calls; the download necessarily needs network.
Use the offline restore procedure below only during an explicitly approved
recovery with every process stopped. Keep the recovery spending hold intact.

`ARB_BACKUP_TRANSPORT` optionally overrides the absolute built
`artifacts/api-server/dist/backup-storage.mjs` path for custom packaging.
It is an operator setting, never browser input. The API sets it automatically.
Local receipts, private databases and snapshots must remain excluded from Git
and deployment images.

## Restore offline

1. Disable incoming requests and stop **all** API instances, detached dashboard
   workers, CLI/continuous scanners, and external SQLite clients. Wait for any
   bounded in-flight scan to finish; do not allow old workers to resume afterward.
   Record the database path and snapshot date before proceeding.
2. Retrieve a known-good snapshot and run `verify` against it.
3. Restore to the deployment's intended persistent path:

```sh
python -m src.store_backup --database /absolute/persistent/path/arb_scanner.db \
  restore backups/scanner-YYYYMMDDTHHMMSSZ.sqlite3 \
  --offline --accept-snapshot-history
```

4. Check the JSON result's `snapshot`, `previousStoreBackup`, and
   `dashboardScansPausedUntil`. Start one scanner/API installation with the
   same `ARB_DB_PATH`. Read saved history and manual-scan status, without
   submitting a paid scan. Confirm the expected observations/quota history
   and zero dashboard attempts until the reported expiry.

Restore validates and stages the whole snapshot before replacement. Updated
readers/writers hold a shared per-store maintenance lease for their entire
SQLite connection lifetime; restore needs the exclusive lease and refuses
while they are active. These locks do not coordinate old application versions,
external SQLite clients, other machines, or a filesystem without working
POSIX locks. Stopping every process is still mandatory. Never delete
`*.maintenance.lock` files to bypass a busy-store error.

If a target exists, its complete newer state is saved first as a verified
`arb_scanner.db.before-restore-<timestamp>.sqlite3` rescue backup. That file can
itself be restored. Recovery does **not** merge timelines: observations after
the chosen snapshot will only be available in the rescue copy. Preserve/upload
the rescue copy too. The tool checkpoints the old WAL before atomically
replacing the store. It refuses unexplained leftover WAL/SHM/journal files.

If the existing target is too corrupt to preserve as a verified snapshot, the
tool refuses replacement. With everything stopped, preserve/move the **entire**
old store directory, including all sidecars, for later investigation. Restore
into a new absent file path/directory, then configure all processes to use that
one path. Do not delete a corrupt store or individual sidecars to force success.

Saved running/queued attempts become interrupted failures with their original
IDs/start times retained; no job is resumed. All restores add a persisted
**at least 24-hour dashboard scan hold**, even for old snapshots whose saved
attempts have already aged out. This covers unknown attempts between snapshot
and recovery. A pre-existing longer hold is preserved. Restarting does not reset
the hold. Duplicate request IDs remain idempotent. Cooldown/daily limits resume
normally after the hold, still considering any applicable retained attempts.
CLI scans remain outside dashboard attempt limits; do not use them to bypass
recovery safeguards.

## Offline recovery drill

```sh
python -m unittest discover -s tests -v
```

The tests use temporary stores only, synthetic historical observations, and
mocked worker execution. Recovery tests block Python socket connections.
They cover full recovery, limits across restarts, stale snapshots, WAL-backed
live backups, ID continuity/idempotency, interrupted jobs, corrupt/missing
tables, changed contents, unsupported versions, active-store refusal, rescue
snapshots, explicit initialization, legacy migration and failed publication.
No real store, API credits, Discord messages, or deployment is involved.
