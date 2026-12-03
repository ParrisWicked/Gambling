# Off-machine backup verification record

Run on 2026-12-03 against the development workspace's existing SQLite store.
No production deployment, restore, migration, initialization, paid odds request
or webhook delivery was performed.

## Results

- The running API automatically created a verified snapshot and uploaded it to
  private Replit App Storage. Its workflow logged successful completion.
- An additional operator-triggered backup created a second dated generation.
  Listing remote completion receipts confirmed that both remained available.
- The first generation was downloaded through the operator command's underlying
  download routine to a separate, temporary offline-drill directory.
- Receipt, byte length, full-file SHA-256 and the complete embedded table
  manifest matched. Downloaded file permissions were `0600`.
- The downloaded snapshot passed the SQLite verifier again with Python socket
  connections blocked. This verification was offline; the preceding download
  necessarily used the network.
- Temporary drill files were removed. Both cloud generations were retained.
  The configured live database was not replaced or restored.

Verified remote generation:

```text
scanner-20261203T022027902501Z-0362738861954c17b674adc89fed4476.sqlite3
303104 bytes
SHA-256: 12eb46541780d0094a2195ba29b6efd756823f68bc0419bddf09b157654b3c4e
```

This historical record is not a current backup-health indication. Use the
operator commands in `BACKUPS.md` to list and verify actual stored generations.

## Other checks

- All 95 Python scanner tests passed, including 12 new off-machine backup tests.
  The new drills use temporary synthetic stores, in-memory remote storage and
  blocked socket connections.
- API TypeScript typecheck and build passed.
- Transport rejected missing private configuration, public-path overlap in both
  directions, path traversal, and an invalid object name without accessing cloud
  objects.
- API and dashboard workflows started successfully. The public sign-in landing
  page rendered normally; this work did not change signed-in UI.

The schedule runs only while the single API process is running. It is not a
guarantee of hourly execution on a stopped or sleeping host. Remote generations
are retained indefinitely; storage usage will grow until an operator approves
a separate retention policy.

## Actual isolated restore rehearsal — 2026-12-03

The earlier record above proved download/verification, **not restoration**.
The operator-triggered `src.recovery_rehearsal` command now provides that
separate check. Its sanitized machine-readable result is retained in
[recovery-rehearsal-report.json](recovery-rehearsal-report.json).

Selected the newest receipt-bearing generation returned by a real private
storage listing at rehearsal time:

```text
scanner-20261203T061944650403Z-f09f98dbd7374ca498f342619ffc7451.sqlite3
SHA-256: 5028b837c19594a07bb7aaf06403372e7428730524880e3bf284ec9853539523
Snapshot: 2026-12-03T06:19:44.700352+00:00
Rehearsal: 2026-12-03T06:22:07.129035+00:00
```

This was a real download of an existing copy, not a synthetic cloud upload or a
dependency transport check. Receipt/SHA/size/manifest verification passed.
The downloaded copy was restored into an absent path inside a private temporary
directory with explicit offline/history acceptance. All 12 restored tables
matched the selected backup, allowing only documented recovery/migration
changes. History included:

- 10 observations, 12 scan/quota records and 3 dashboard attempt records.
- 112 hedge comparisons, 4 Kalshi scan records and 47 event quote snapshots.
- No saved alert/dedup rows or spending-ledger rows in this generation.

The isolated target had zero available dashboard attempts and a persisted hold
until `2026-12-04T06:22:07.127916+00:00`; reopening retained that hold. This expiry
belongs to the deleted temporary store, **not the running scanner**.

There were no queued/running jobs or in-flight spending requests in the selected
generation. The report therefore records interruption handling as
`not_present_in_selected_snapshot`, rather than claiming real unfinished work
was observed. The new offline regression suite separately checks both dashboard
and spending interruption transitions, exact ID/start-time preservation,
missing/changed history detection (including future additive tables), corrupt
downloads, legacy migration, longer holds, missing live stores, cleanup and
sanitized failure output.

Temporary private downloads/restored files were removed before reporting
success. `ARB_DB_PATH` was not modified or opened by the rehearsal; no live
restore, migration, worker start, odds request, webhook, cloud upload/deletion,
or health-metadata update occurred. Every remote generation was retained.

This is historical acceptance evidence for one selected copy, not continuous
backup health or proof that later observations are recoverable. Repeat using
the exact operator command in `BACKUPS.md` when fresh evidence is needed.
