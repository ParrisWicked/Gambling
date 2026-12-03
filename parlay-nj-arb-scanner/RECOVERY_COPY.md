# Separately protected recovery copy

## Status and threat

The operator explicitly approved **a one-time independent-account encrypted
export without Object Lock**. Destination/account access and independent key
custody still need to be established before execution. No independent-account
copy has been uploaded, no retention lock has been enabled, and no additional
copy has been verified. This document must not be used as evidence of protection.

The existing transport supports only list, create-only upload, and download.
Every dated snapshot and completion receipt is retained, but application-level
no-deletion is not an administrator-proof retention policy. Loss of the project
or deletion of its App Storage bucket can remove every generation together.
A second prefix or bucket under the same administration is not an independent
recovery boundary.

The live architecture remains one SQLite database on one shared persistent
filesystem. Recovery exports are inert historical files, never live replicas.
This work must not initialize, migrate, restore, start scanners, or request odds.

## Supported choices requiring approval

### A. Independent-account encrypted export — recommended first

Make one operator-controlled export of a receipt-bearing verified snapshot to
a private S3 Standard bucket in a separate AWS account. Keep AWS account
administration, MFA and recovery access outside this project's credentials.
Do not give the application AWS delete or bucket-administration permissions;
prefer an operator-run transfer with no AWS credentials in the application.

Encrypt the snapshot and receipt together on the operator's trusted workstation,
for example with age recipient encryption. Keep the private decryption identity
and a tested spare outside Replit and outside the destination cloud account.
Never put it in chat, Git, logs, or the export itself. Encryption at rest supplied
by a storage provider alone is not independent key custody.

This protects against deletion of the Replit bucket, but **not** deletion by
the separate account's administrators. Loss of all decryption keys makes the
export unrecoverable. A one-time export protects history only through its
snapshot date; it does not add a recurring export schedule.

### B. Independent-account export plus S3 Object Lock

Use the same independent ownership and encryption, with S3 Versioning and
Object Lock. Proposed initial scope: one export with **30-day fixed compliance
retention** on its encrypted archive and any required recovery metadata.
No indefinite legal holds, event holds, automatic expiry/deletion, or ongoing
uploads are proposed. Exact account, region, bucket, scope, mode and duration
must be approved before configuring anything.

Consequences:

- Enabling Object Lock cannot be undone for that bucket; versioning cannot
  subsequently be suspended.
- Compliance retention cannot be shortened or removed from a protected
  version, even by the AWS root user. Retention may be extended. AWS documents
  account deletion as an exception, so this is not protection from every
  possible account-loss event.
- Governance mode is an alternative for reversible trials, **not equivalent**
  administrator protection: a suitably privileged user can bypass it, including
  through the console. A legal hold can also be removed by a permitted user.
- Delete markers can hide a locked version without deleting it. Preserve
  version IDs in the independent recovery record and retrieve those versions.
- Locked bytes keep accruing storage charges. Expiry makes them deletable;
  it does not delete them. No pruning is authorized by choosing retention.
- Locking data does not protect encryption keys from loss or deletion.

Do not attempt to administer the underlying Replit-managed GCS bucket through
undocumented permissions. Replit's documented App Storage surface does not
establish a supported immutable-retention configuration for this project.
No such lock has been checked or claimed on the existing bucket.

## Costs to approve

Public list prices checked on 2026-12-03; reconfirm the selected region and
account's pricing before execution. These are estimates, not a spend cap.

- Replit App Storage lists $0.015/GiB-month for existing storage,
  $0.05/GiB data transfer, $0.0004/1,000 basic operations and
  $0.005/1,000 advanced operations, with a seven-day minimum storage
  billing period. Export downloads add transfer and request usage.
- AWS S3 Standard in US East (N. Virginia) lists $0.023/GB-month for the first
  50 TB, $0.005/1,000 PUT/COPY/POST/LIST requests and $0.0004/1,000 GET/other
  requests. Internet read-back can add AWS data-transfer charges depending on
  account allowances. Do not assume free-tier eligibility.
- As a storage-only illustration, a retained 1 GB archive costs about
  $0.023/month at that AWS tier, excluding transfer, requests, taxes and other
  services. This is not a measurement of this scanner's current snapshot size.
- Both choices incur storage, upload/read-back requests and transfer.
  Retaining repeated complete exports increases usage with every generation;
  there is no approved deletion policy. No KMS key, archive-tier retrieval,
  additional hosting, paid scans, or recurring export service is proposed.

Approval must identify the independent account/destination and region, one-time
versus recurring scope, encryption/key custody, retention mode/duration if any,
and acceptance of usage charges and key-loss/retention consequences.
No usable S3 integration was returned by the integration catalog during this
assessment. Agree an operator-run transfer or another supported access method
before execution; never request credentials in ordinary chat.

## Acceptance procedure after approval

### Operator account setup for the approved unlocked export

The operator needs AWS setup guidance; no AWS destination is established yet.
Use the AWS website directly for signup, identity/payment details and MFA;
never send these through this project or chat.

1. Create a standalone account controlled by the operator, not by the Replit
   project or its collaborators. Protect its email and account-recovery access.
   Review the signup plan, billing terms and support choice before accepting.
2. Enable root-user MFA and store recovery material safely outside Replit.
   Do not create root access keys. Use AWS's recommended non-root administrative
   access for routine bucket management.
3. In S3, create a **general purpose** bucket in **US East (N. Virginia),
   `us-east-1`**, unless a different region is explicitly chosen. Choose a unique
   name without personal information.
4. Keep **Bucket owner enforced / ACLs disabled**, all **Block Public Access**
   settings enabled, and **SSE-S3** default server-side encryption. Do not add
   a public bucket policy or website hosting. This server-side encryption is
   additional to, not a substitute for, the planned client-side encryption.
5. Leave **Object Lock disabled**. Versioning may remain disabled for this
   uniquely named one-time export. Do not enable retention, lifecycle deletion,
   replication, KMS keys or additional services for this setup.
6. Optionally add an AWS billing budget alert. An alert is not a hard spending
   cap and does not authorize additional services.
7. Confirm setup without sharing credentials. Before any transfer, agree the
   destination and prepare client-side encryption on a trusted computer.
   A phone/browser can handle account setup, but the documented command-line
   encryption and genuinely offline verification need a suitable computer.

**Preparation status (2026-12-03):** steps 1–3 below were completed for the
receipt-bearing snapshot taken 2026-12-03 05:17 UTC. It was downloaded with
receipt checks to the Git-ignored private `backups/recovery-export/` folder,
and it passed the full offline verifier. Its receipt is stored next to it. This
copy has not been encrypted, uploaded or verified in a separate account, so it
is not yet a protected recovery copy.

**Destination change (2026-12-03):** the operator replaced the AWS bucket with
their own personal cloud drive, controlled outside Replit. Encryption is a
7-Zip AES-256 archive with encrypted file names, created on the operator's
Windows computer. The password is kept only in the operator's password
manager. Verification means downloading the archive from the drive again,
extracting it, and matching the plaintext SHA-256 and byte length to the
download receipt. That receipt identifies a snapshot that already passed the
full offline verifier. A personal drive has no retention lock and offers no
protection against deletion by the drive account's owner.

Encryption may instead run in this project using only the operator's age
**public** recipient (`age1…`, not a secret). That would not add exposure,
because the plaintext already exists here. The private identity must still be
generated and kept only on the operator's computer. Decryption and the final
offline verification must happen there.

An empty bucket alone is not a recovery copy. Do not upload an unencrypted
SQLite file, private receipt, account credential or decryption identity.

1. Record the approved scope without credentials. Select an actual
   receipt-bearing snapshot using the existing operator `list` command in
   `BACKUPS.md`. Do not treat an unreferenced snapshot as complete.
2. Download using `src.store_backup_remote download` to a new private offline
   path, never the live database. This already checks the receipt's snapshot
   name, bytes, full-file SHA-256 and embedded manifest. Preserve its matching
   remote receipt in the private export package, not in Git.
3. Run `python -m src.store_backup verify PATH` offline. Keep the full receipt,
   hash, snapshot time, manifest and verifier version with the private recovery
   record. Hashes establish accidental-corruption checks, not authenticity
   against an attacker able to rewrite both file and receipt.
4. On the operator workstation, encrypt the verified snapshot and receipt.
   Record the encrypted archive's SHA-256 and byte length in an independently
   held private recovery record. Use private temporary directories, refuse
   overwrites, and never expose plaintext via a public URL or app route.
5. Upload under a unique dated name to the approved separate account.
   If locking was approved, check the actual uploaded version's retention
   mode and retain-until date; a configured bucket default alone is not proof.
   Retain the bucket/key/version references privately, outside Replit.
6. Download the exact uploaded archive/version to a different private path.
   Compare its encrypted SHA-256 and length to the independent record.
   Disconnect network access; decrypt with the separately held identity,
   compare plaintext SHA-256/size against the original receipt, and run the
   complete offline SQLite verifier again. Check the full manifest/table
   inventory, not merely that SQLite can open it.
7. Record success only after all checks pass, including decryption. Preserve
   the independent copy and original App Storage generations. On failure,
   report failure and preserve the known-good copies; do not restore, start a
   worker, reset spending safeguards or mark backup health green.

Record only a sanitized verification outcome in project documentation:
verification date, snapshot date, all checks passed/failed, one-time scope,
and retention mode/duration if used. Keep private history, hashes, account
identifiers, bucket paths and keys out of Git. This copy's verification must
not change the scheduler's primary-backup health or imply continuous auditing.
No verification outcome is recorded yet.

## Primary references

- [Replit App Storage](https://docs.replit.com/features/data-and-storage/object-storage)
- [Replit App Storage billing](https://docs.replit.com/billing/object-storage-billing)
- [AWS S3 Object Lock modes and version behavior](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock.html)
- [AWS Object Lock limitations, encryption and delete markers](https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock-managing.html)
- [AWS S3 pricing](https://aws.amazon.com/s3/pricing/)
- [AWS account setup](https://docs.aws.amazon.com/IAM/latest/UserGuide/getting-started-account-iam.html)
- [AWS root-user safety](https://docs.aws.amazon.com/IAM/latest/UserGuide/root-user-best-practices.html)
- [AWS S3 bucket creation](https://docs.aws.amazon.com/AmazonS3/latest/userguide/create-bucket-overview.html)
