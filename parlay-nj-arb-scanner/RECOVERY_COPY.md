# Separately protected recovery copy

## Status and threat

The operator removed the one-time Windows archive from this task's scope.
No separate recovery archive has been uploaded or verified, and no Object Lock
has been enabled. The scheduled R2 snapshot passed upload read-back
verification; its latest receipt-bearing generation was downloaded again and
passed offline verification. The operator confirmed that public access on the
scheduled bucket has been disabled. This document does not claim a separate
recovery archive exists.

The existing transport supports only list, create-only upload, and download.
Every dated snapshot and completion receipt is retained, but application-level
no-deletion is not an administrator-proof retention policy. Loss of the project
or deletion of its App Storage bucket can remove every generation together.
A second prefix or bucket under the same administration is not an independent
recovery boundary.

The live architecture remains one SQLite database on one shared persistent
filesystem. Recovery exports are inert historical files, never live replicas.
This work must not initialize, migrate, restore, start scanners, or request odds.

## One-time destination (out of current scope)

The operator initially requested Cloudflare R2 as the destination for a
one-time encrypted archive, replacing the personal cloud drive, and requested
that new scheduled backups use R2. The operator later removed the one-time
archive from this task's scope and chose to close based on the verified
scheduled R2 setup. Existing Replit App Storage generations remain in place and
must not be deleted or migrated. The scheduled-backup R2 settings use Automatic
placement, and a receipt-bearing snapshot passed server-side upload read-back
verification. No separate recovery-archive bucket or Windows read-back is
claimed.

Use two private R2 buckets in an operator-controlled Cloudflare account:
one for new scheduled snapshots and a separate one for the encrypted recovery
archive. Scope the application's object credential to the scheduled-backup
bucket only. Create the recovery archive on the operator's trusted Windows
computer with 7-Zip AES-256 and encrypted file names. The archive contains the
snapshot and its receipt; keep the password only in the operator's password
manager. Do not place the recovery password or Cloudflare credentials in chat,
Git, logs, or the archive.

The one-time copy protects against loss of the Replit bucket, but not against
deletion by the Cloudflare account owner or loss of the account. No retention
lock or lifecycle deletion is part of this setup. Preserve the original
App Storage generations. New scheduled backups target the other R2 bucket, but
do not treat them as healthy until a snapshot and receipt are verified there.

R2's current public pricing lists Standard storage at $0.015/GB-month, with
10 GB-month, 1 million Class A requests, and 10 million Class B requests
included monthly; internet egress is free. Allowances are shared across the
Cloudflare account, so usage above them may incur charges. Recheck the current
account billing terms before enabling R2. The current snapshot is only about
5 MB; this is not a guarantee of zero charges or an estimate of all account
usage.

## Optional future archive procedure

The following procedure is retained only if the operator requests a separate
encrypted archive later; it was not performed as part of the current task.

Use the Cloudflare dashboard for this one-time transfer so the application
token cannot access the separate recovery archive and no API token is needed
on the Windows computer.

1. Sign into the operator-controlled Cloudflare account, enable R2 if needed,
   and review its billing terms. Never send account recovery details through
   this project or chat.
2. Create a uniquely named private bucket for the recovery archive, separate
   from the scheduled-backup bucket. Automatic
   location is Cloudflare's default; choose a jurisdiction-specific location
   only if required by the operator. Use Standard storage. Keep the bucket
   private: do not enable public access, a custom domain, lifecycle deletion,
   or a retention setting.
3. From the Git-ignored `parlay-nj-arb-scanner/backups/recovery-export/`
   folder in the Replit workspace, download both the `.sqlite3` snapshot and
   its matching `.verified.json` receipt to a private folder on Windows.
4. In 7-Zip, add both files to one `.7z` archive. Set encryption to AES-256
   and enable **Encrypt file names**. Enter the password only in 7-Zip and
   retain it only in the operator's password manager.
5. In the Cloudflare dashboard, open the recovery-archive R2 bucket, choose
   **Upload**, and upload only the encrypted `.7z` archive. Do not upload
   either plaintext file.
6. Download that archive from the bucket into a different private folder.
   Extract it, compare the extracted snapshot's SHA-256 and byte length to
   the receipt, and run the full offline SQLite verifier again. Keep network
   disconnected for decryption and offline verification when practical.
7. Record success only after the read-back, decryption, receipt comparison,
   and full offline verification all pass. On failure, preserve both copies;
   do not restore, start a worker, run a paid scan, or mark backup health green.

**Scheduled R2 verification (2026-12-04):** the receipt-bearing snapshot dated
2026-12-04 19:52 UTC was downloaded again from the scheduled R2 bucket into the
Git-ignored private folder. The snapshot passed the full offline verifier and
its receipt is stored beside it. The operator removed the separate Windows
archive from current scope; no such archive is claimed.

If the optional archive is requested later, record only a sanitized outcome:
verification date, snapshot date, pass or fail, and that it is a one-time copy
without a lock. Keep private history, hashes, account identifiers, bucket
paths, and credentials out of Git. Archive verification must not change
primary-backup health or imply continuous auditing. After a successful
independent verification, use the date-only command in `BACKUPS.md` to record
the verification and snapshot dates. The dashboard warns when no record exists
or the snapshot date is more than 90 days old, even if the old copy was just
rechecked. This is an age reminder, not a live check that the external copy
still exists.

## Primary references

- [Cloudflare R2 pricing](https://developers.cloudflare.com/r2/pricing/)
- [Create R2 buckets](https://developers.cloudflare.com/r2/buckets/create-buckets/)
- [R2 data location](https://developers.cloudflare.com/r2/reference/data-location/)
- [Upload objects through the dashboard](https://developers.cloudflare.com/r2/objects/upload-objects/)
- [Download objects through the dashboard](https://developers.cloudflare.com/r2/objects/download-objects/)
- [R2 S3 API tokens](https://developers.cloudflare.com/r2/api/tokens/)
