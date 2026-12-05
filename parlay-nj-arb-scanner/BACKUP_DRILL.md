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

## Older-generation upgrade acceptance

The rehearsal now accepts multiple exact names selected by the operator from
the read-only remote listing. It downloads each selected snapshot and receipt,
then reports its source/resulting schema version, migration steps, retained
history counts, and interruption cases independently. A missing queued/running
job or in-flight request is reported as
`not_present_in_selected_snapshot`; synthetic test records are not represented
as observed remote interruptions. A failure for one selected generation does
not hide the results for later names, and the command exits nonzero if any
generation fails.

The automated rehearsal suite covers synthetic copies for schema versions 4
through 10, including the preserved legacy schema-9 ledger. Those tests verify
code paths; the real selected-copy results follow.

### Selected older Replit App Storage generations — 2026-12-05

A read-only inventory found 65 existing generations: 8 schema-5, 24 schema-6,
and 33 schema-9 copies. No unreadable generations were found. Following the
oldest-per-version selection rule, the oldest generation in each represented
version was rehearsed. No generations with schemas 4, 7, or 8 were present in
this listing, so those versions have automated coverage only.

| Generation | Snapshot (UTC) | Schema migration | Tables checked | Key retained history |
| --- | --- | --- | ---: | --- |
| `scanner-20261203T022027902501Z-0362738861954c17b674adc89fed4476.sqlite3` | 2026-12-03 02:20:27 | 5 → 10 | 25 | 10 observations, 8 scans, 60 comparisons |
| `scanner-20261203T035612833039Z-2b689e5a67f646a4b3cd86fef998322f.sqlite3` | 2026-12-03 03:56:12 | 6 → 10 | 25 | 10 observations, 12 scans, 112 comparisons, 47 event snapshots |
| `scanner-20261203T171401525747Z-5e69281a5f144068961ffd4460541f8a.sqlite3` | 2026-12-03 17:14:01 | 9 → 9 (preserved legacy ledger) | 16 | 10 observations, 12 scans, 112 comparisons, 47 event snapshots |

All three rehearsals passed full table/history comparison, restored to isolated
temporary stores, and retained their migration/restore safeguards after reopen.
None contained queued/running dashboard or spending scans or in-flight spending
requests; each interruption case is explicitly reported as
`not_present_in_selected_snapshot`, not as an observed recovery. All temporary
files were removed. The live store was not opened, no workers or odds requests
were started, and no remote objects were written or deleted. Per-generation
SHA-256 values, all history counts, and each interruption result are in
[recovery-rehearsal-older-generations-report.json](recovery-rehearsal-older-generations-report.json).

This confirms the selected oldest copies for every schema version found in this
existing App Storage listing; it does not establish that every one of the 65
copies was individually restored or prove current live-history completeness.
