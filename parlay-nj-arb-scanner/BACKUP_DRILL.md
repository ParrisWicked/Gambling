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
