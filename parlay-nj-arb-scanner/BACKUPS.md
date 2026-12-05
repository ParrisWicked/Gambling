# SQLite backup and restore

For opt-in, sanitized failure/recovery notifications while the dashboard is
closed, and the separate independent API watchdog, see
[BACKUP_NOTIFICATIONS.md](BACKUP_NOTIFICATIONS.md). Both senders are disabled
until their outbound destinations are explicitly approved.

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
The automated R2 scheduler below supplies off-machine storage, but does not make
the live hosting filesystem durable.
Choose a backup frequency based on acceptable loss of observations since the
last snapshot. Verify snapshots after copying them back from storage.

## Configure Cloudflare R2

Create the R2 bucket in the operator-controlled Cloudflare account. Keep it
private, use Standard storage, and do not enable public access, lifecycle
deletion, or retention rules. Cloudflare's Automatic location is the default;
choose a fixed jurisdiction only when data-residency requirements call for it.

Create an R2 API token with **Object Read & Write** permission scoped to the
scheduled-backup bucket only. Cloudflare documents this permission as list,
read, and write access to objects in selected buckets; it does not need bucket
administration or object deletion. Keep the Access Key ID and Secret Access Key
in the workspace Secrets flow. Never put them in Git, logs, or ordinary chat.

Set these non-secret runtime values for the API server:

- `ARB_R2_ACCOUNT_ID`: Cloudflare account ID
- `ARB_R2_BUCKET`: private bucket for scheduled snapshots
- `ARB_R2_JURISDICTION`: `default`, `us`, `eu`, or `fedramp`

The runtime constructs the R2 S3 endpoint from the account ID and jurisdiction
and uses region `auto`. The optional `ARB_R2_PREFIX` defaults to
`scanner-backups/`; do not point it at a public or user-facing prefix.

Use a separate private R2 bucket for the operator-only encrypted `.7z` recovery
archive. Do not grant the scheduled-backup token access to that bucket; upload
and read it back through the Cloudflare dashboard from the Windows computer.
This keeps the application credential out of the separately managed recovery
copy.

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

**Storage:** Cloudflare R2 in the configured private bucket under
`scanner-backups/`. The application uses the S3-compatible API over TLS and
does not expose snapshots through an HTTP route, public bucket, or signed URL.
Use a bucket-scoped R2 **Object Read & Write** token; it can list, read and write
objects but must not have bucket-administration or delete permission. Keep its
Access Key ID and Secret Access Key in Replit Secrets, never in source, logs,
or ordinary environment values. Set `ARB_R2_ACCOUNT_ID`, `ARB_R2_BUCKET`, and
`ARB_R2_JURISDICTION` as non-secret configuration. R2 storage failure never
falls back to local-only success.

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

### Backup health warnings

Every private dashboard page shows **Backup health**, separate from API-credit
warnings. It refreshes saved metadata every 30 seconds and with “Refresh saved
data.” The owner-only `GET /api/scanner/backup-health` remains independent of
saved scanner data, so a missing/corrupt live store cannot hide the warning.
It never opens live SQLite, requests odds, contacts storage, creates a backup,
or restores anything. A failed health request displays “Unavailable,” not a
cached green status. Only timestamps, status, interval and the two sanitized
off-site dates are returned: no database paths, object names, manifests, table
counts, hashes, provider errors, credentials or private observations.

The same Backup health area has a separate **Off-site recovery copy** notice.
It shows “No off-site copy” until an operator records verification, and shows
“Overdue” when the snapshot date is more than 90 calendar days old. Rechecking
an older snapshot does not make its protected history current.
This notice does not change primary backup health. After independently
verifying a recovery copy, record only the verification and snapshot dates:

```sh
python -m src.recovery_copy record --verified-on YYYY-MM-DD --snapshot-date YYYY-MM-DD
python -m src.recovery_copy status
```

The record is `offsite-copy-verification.json` in the scanner project and
contains only the two dates and a format version. The command does not inspect
the copy, contact cloud storage, run scans, or restore data. Record a date only
after completing the applicable recovery-copy read-back and offline checks.

Check the same summary entirely offline from the scanner directory:

```sh
python -m src.store_backup health
# An explicit store path, if required:
python -m src.store_backup --database /absolute/persistent/path/arb_scanner.db health
```

The command returns JSON (exit 0 for a readable health result; inspect `state`,
not just the exit code). States are:

- `missing`: no completed verified off-machine backup recorded for this store.
- `healthy`: the last successful upload passed SHA-256 and SQLite manifest
  read-back verification, and its completion receipt was uploaded.
- `stale`: no success within `ARB_BACKUP_INTERVAL_SECONDS` **plus a fixed
  five-minute grace period**, allowing the scheduled attempt time to finish.
- `verification-failed`: the latest attempt failed source/snapshot/read-back
  integrity verification, or local health metadata is malformed.
- `storage-copy-failed`: upload, download or completion-receipt publication
  failed. An uploaded snapshot without a completed receipt is not success.
- `unavailable`: configuration is invalid or health metadata cannot be read.

Failures take precedence over stale/missing; `overdue` additionally indicates
an aged previous success. The previous successful verification and snapshot
times remain visible after a failed attempt. Only an entirely successful backup
clears the failure and advances the success time. Metadata is stored atomically
with owner-only permissions in `<database>.backup-health.json`, outside SQLite
and excluded from Git/deployment images. It is per store, even when two stores
share a directory. Do not manually edit timestamps to dismiss a warning.
Older installations initially show `missing` until their next successful
scheduled/operator off-machine backup; the older shared convenience receipt is
not imported because it does not identify the source store. Local-only backups
and offline `verify` commands do not establish off-machine recovery health.

**Limits:** this is evidence from the last attempt, not a continuous cloud
audit or proof a remote object has not since been removed. If the worker stops
or an attempt is interrupted, no success advances and health becomes stale
after the configured interval and grace. If the whole API is unavailable,
the dashboard cannot report fresh health. Backups still cannot run while the
API is stopped/asleep. Recovery copies and metadata are not live replicas.

**Action:** check the running API scheduler and R2 configuration,
then use `python -m src.store_backup_remote once` to make a new verified
off-machine backup. For verification failures, preserve the damaged source or
snapshot for investigation and follow the offline verification/recovery
procedure; do not initialize a new store to silence the alert. Confirm health
returns to `healthy` after success. No health warning grants scan permission or
changes API-credit rules.

**Retention proposal — not approved or active:** to balance short-term recovery
points with longer audit/recovery history, propose retaining:

- The 48 newest receipt-backed hourly generations (about two days at the normal
  schedule).
- The newest receipt-backed generation from each UTC day for the most recent
  30 days.
- The newest receipt-backed generation from each UTC month for the most recent
  12 months.
- Any explicitly pinned pre-upgrade, incident, or known-good generation until
  the owner releases that pin after recovery needs are resolved. A generation
  selected by more than one tier is retained only once.

This is a proposal, not a legal or regulatory retention determination. The
database snapshots include financial-ledger and spending history, so the owner
must confirm applicable audit obligations and acceptable recovery-point loss;
keep a longer window if those requirements call for it. Retention tiers apply
only to complete snapshot/receipt pairs. Unreceipted partial uploads are not
recoverable backups and need a separately approved cleanup rule.

**Nothing is currently pruned:** all existing dated R2 generations and receipts
remain retained. There is no automatic deletion, lifecycle expiry, rolling
overwrite, or "latest" object. The application transport and its bucket-scoped
credential do not have object-delete capability. Do not add cleanup or enable
bucket lifecycle deletion until the owner explicitly approves the retention
windows and cleanup criteria. Before any removal, pin required pre-upgrade and
incident copies, verify the generations that will remain, and confirm an
independent recovery copy has passed read-back and offline verification. If
there is no independently verified copy, do not prune. Existing Replit App
Storage generations are outside this proposal and must remain untouched.

Temporary local upload/download files are removed after each completed/failed
attempt; they are not independent live stores.

**History boundary:** existing Replit App Storage generations are left in place
and are not migrated or deleted. New scheduled backups use R2 only. Use the
read-only legacy transport described below to list or download the older
generations while App Storage access remains available.

**Runtime requirements:** one always-running API installation on the shared
local filesystem with a persistent store, Python, Node, the built API transport,
and valid R2 account, bucket, jurisdiction, and scoped object credentials. The
hourly interval is not a platform scheduler: it cannot run while the API is
stopped/asleep or the machine is lost. Restart takes a fresh immediate snapshot;
failures never cause creation of an empty replacement store. Configure an
always-running hosting process if an hourly recovery point is required. No
hosting setting is changed by this integration.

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

### Read historical Replit App Storage generations

Existing App Storage generations are retained but are not copied to R2. To
list or download them, use the read-only legacy transport; it cannot upload.
Run from `parlay-nj-arb-scanner/` after building the API transport:

```sh
ARB_BACKUP_TRANSPORT=../artifacts/api-server/dist/backup-storage-legacy.mjs \
  python -m src.store_backup_remote list
ARB_BACKUP_TRANSPORT=../artifacts/api-server/dist/backup-storage-legacy.mjs \
  python -m src.store_backup_remote download scanner-YYYYMMDDTHHMMSSffffffZ-ID.sqlite3 \
  backups/legacy-offline.sqlite3
```

Use only an exact receipt-bearing name returned by the legacy `list` command.
The existing private App Storage configuration must remain available for this
read-only access.

### Rehearse restoration of explicitly selected remote generations

The separate operator-only rehearsal downloads selected existing recovery
copies, restores each **only into its own fresh private temporary directory**,
and checks the restored history. It cannot accept a restore destination or change
`ARB_DB_PATH`. The running API does not need to be stopped for this rehearsal:
`--offline` is passed to restore for the isolated target, which has no workers.
This is not permission to restore the live store while its processes run.

```sh
# List existing completion receipts; this makes no backup or remote changes:
python -m src.store_backup_remote list
# Select one or more exact returned names, removing only the .verified.json suffix:
python -m src.recovery_rehearsal \
  scanner-YYYYMMDDTHHMMSSffffffZ-ID.sqlite3 \
  scanner-YYYYMMDDTHHMMSSffffffZ-ID.sqlite3 \
  --accept-snapshot-history
```

Replace each example with an actual listed generation chosen by the operator.
Every name and the history-acceptance flag are required; there is no implicit
"latest", scheduler, HTTP route, UI control, or custom target. Use distinct
names when selecting more than one copy. The built transport and private
storage access described above are required. A missing receipt, failed
download, invalid snapshot or failed acceptance check exits nonzero and emits
only sanitized per-generation results, never raw provider/SQLite errors. The
whole command fails if any selected generation fails. It validates every name
before network access and rejects duplicates. To rehearse retained Replit App
Storage generations, set
`ARB_BACKUP_TRANSPORT=../artifacts/api-server/dist/backup-storage-legacy.mjs`
for this same command; that transport remains read-only.

The rehearsal uses `store_backup_remote.download_verified` to check the
receipt, full-file SHA-256, byte length and embedded manifest. Then it invokes
`store_backup.restore` with both offline/history confirmations against a
separate absent temporary target for each selected generation. It reports the
source and resulting schema version, migration steps applied, and allowlisted
history counts for each generation. It verifies:

- Every table's schema, row count and complete row fingerprint, including
  observations, alert/dedup records, scan/quota history, comparisons, full quote
  snapshots, additive tables, SQLite sequences and spending records.
- Original job/request IDs, start times and all other fields, allowing only
  documented interrupted-job changes: queued/running dashboard and spending
  scans fail with stale process identities removed; in-flight spending requests
  become uncertain. No saved job resumes. A snapshot with no unfinished work
  reports `not_present_in_selected_snapshot`, **not** a fabricated interruption
  pass. Synthetic fixtures cover these transformations separately.
- Required legacy additive migrations, a persisted hold lasting at least a
  full rolling 24 hours from restore (preserving a longer saved hold), blocked
  paid scans during that hold, and the same hold/status after reopening.
- Owner-only snapshot/target permissions and unchanged downloaded bytes.

Success prints a sanitized JSON report with the selected generation, SHA-256,
snapshot/rehearsal times, allowlisted history counts, check outcomes and the
**temporary copy's** hold expiry. It omits private row contents/IDs, local and
bucket paths, arbitrary table names, credentials and raw errors. Save stdout
to a separate operator report file if required; never redirect it over a store
or snapshot. The JSON is emitted only after private temporary files are
removed. A force-killed process can leave private temporary files that need
operator cleanup; do not run scanners against them.

There is no live database connection, environment change, scanner/worker start,
odds request, webhook, upload, deletion, or backup-health update. The only
remote operations are downloading the selected receipt and snapshot. A pass
proves **that selected copy** restores all history it contains; it does not
prove that newer observations are backed up, certify a second/off-site copy,
establish current backup health, or test storage dependency upgrades/deletion
protection. Keep those checks separate. See [BACKUP_DRILL.md](BACKUP_DRILL.md)
and [recovery-rehearsal-report.json](recovery-rehearsal-report.json) for actual
rehearsal evidence.

`ARB_BACKUP_TRANSPORT` optionally overrides the absolute built
`artifacts/api-server/dist/backup-storage.mjs` path for custom packaging.
It is an operator setting, never browser input. The API sets it automatically.
Local receipts, private databases and snapshots must remain excluded from Git
and deployment images.

## R2 transport integration check

For the separate encrypted recovery archive, see
[Separately protected recovery copy](RECOVERY_COPY.md). Keeping every R2
generation is not immutable retention. The recovery-copy procedure does not
change scheduler health.

Before accepting an upgrade to `@aws-sdk/client-s3` or changing the R2
transport/authentication, run this **opt-in** check from the workspace root
with the bucket-scoped R2 object credentials configured:

```sh
ARB_BACKUP_STORAGE_INTEGRATION=1 pnpm --filter @workspace/api-server run test:backup-storage:integration
```

Without the exact `=1` opt-in the command exits nonzero **before** building or
contacting R2. Missing or malformed configuration, insufficient bucket-scoped
permissions, or a cloud failure also fails rather than skipping or substituting
fake storage. Compilation and offline mocks alone are not enough evidence to
accept a new storage dependency.

The command builds **only** the current `src/backup-storage.ts` against the
installed R2 SDK (external, as in the API build), then exercises
`src.store_backup_remote` with a new temporary synthetic SQLite store. It never
starts the API/scheduler, reads the configured live database, performs a scan,
restores data, adds routes, or modifies saved environment settings. Python
socket access is blocked; only the real Node byte transport contacts storage.
Live database/lock paths, custom transport overrides, paid API credentials,
webhook settings, and App Storage settings are not inherited.

Each invocation creates a random private namespace:
`<ARB_R2_PREFIX>backup-storage-integration/<random-run-id>/`. It checks
empty-prefix listing; snapshot/receipt upload and read-back; receipt listing;
SHA-256, byte length, complete table inventory and offline SQLite integrity;
and a real **412 precondition rejection** when attempting to overwrite either
object type with different bytes. It re-downloads both originals to prove they
survived. Local-only tampering checks prove a wrong SHA or changed SQLite
content cannot be accepted. The fixture includes committed WAL data and an
additive table with a BLOB, not private observations.

**Cloud effects:** each successful run retains two small synthetic objects
(one snapshot and one receipt) in its isolated R2 prefix. Failed runs may retain
fewer objects. The scoped token has no delete permission, so test objects are
retained; do not run the check unless this small storage growth is acceptable.
There is no deletion, production-prefix listing, public ACL, or automatic
pruning. Temporary local stores, receipts and the transport bundle are removed
on normal exit, including handled failures. Success prints fixed `PASS` labels
only; failures do not expose SDK objects, credentials, bucket paths or database
contents. A killed process may leave local temporary files; those are synthetic
and are never recovery copies.

The ordinary Python discovery suite and `pnpm --filter @workspace/api-server
test` remain offline. The latter checks the integration launcher's opt-in and
isolation guards without cloud access. This cloud command is a separate,
explicit pre-upgrade gate, not part of ordinary tests or startup.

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
the hold. Duplicate request IDs remain idempotent. There are no local
cooldown/daily scan-count limits after the hold; monthly spending, saved-balance
and recovery safeguards remain shared by dashboard and CLI scans.

### Restore and rehearsal capacity

Use the local synthetic benchmark to estimate capacity before rehearsing a
large history. It creates private temporary databases, invokes the same
`inventory`, `restore`, and full expected-state comparison used by recovery,
and prints only synthetic row counts and resource measurements:

```sh
python -m scripts.recovery_capacity --rows 10000 50000 100000 \
  --check-space-failure
```

Observed on Python 3.13.11 / SQLite 3.51.1 in the development container. Each
row had a synthetic 696-byte observation payload; the 25-table schema was
otherwise empty. These figures are measurements, not performance guarantees:
storage speed, free memory, SQLite build, and the mix of history tables change
results.

| Synthetic observations | Snapshot size | Inventory | Restore | Full expected-state comparison | Peak process memory | Peak isolated files |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 10,000 | 8.4 MiB | 0.08 s | 0.20 s | 0.17 s | 43.4 MiB | 25.3 MiB |
| 50,000 | 41.4 MiB | 0.36 s | 1.04 s | 0.99 s | 78.4 MiB | 124.2 MiB |
| 100,000 | 82.6 MiB | 0.73 s | 2.08 s | 1.75 s | 122.7 MiB | 247.9 MiB |

The isolated-files figure includes the generated source database, its snapshot,
and the restored copy. At 100,000 rows that was 2.86 times the snapshot size;
the generated source is an extra copy not needed by a selected-copy rehearsal.
For rehearsal, keep at least **three times the snapshot size free** on the
temporary filesystem as a practical margin for the downloaded snapshot,
staging, SQLite sidecars, and filesystem variation. Check the filesystem that
actually contains the temporary directory; a different filesystem may have a
different quota.

Restoring over an existing store also writes a verified rescue snapshot before
replacement. In addition to the already-present source snapshot and store,
reserve at least **one incoming-snapshot size plus one current-store size** of
free space for the staged restore and rescue copy, with additional margin for
SQLite sidecars. If the old store cannot be copied and verified, restore stops
without replacing it.

The full expected-state comparison copies the snapshot into an in-memory
SQLite database and reads every table. Its memory use grows with history size.
The 100,000-row case used 122.7 MiB peak process memory; benchmark the largest
expected history on the target class of machine before planning substantially
larger restores.

The constrained check uses a 2.8 MiB synthetic snapshot and a 512 KiB
per-file limit. It confirmed restore fails, leaves the destination absent, and
removes the staged database and SQLite sidecars. It uses no live store or
remote generation. Large synthetic databases are created only in temporary
directories and removed when the command exits.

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
The restore capacity test also forces a local file-size limit and checks for
leftover staging files. No real store, API credits, Discord messages, remote
generation, or deployment is involved.
