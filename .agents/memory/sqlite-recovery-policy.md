---
name: SQLite recovery spending safeguards
description: Why snapshot restoration must pause dashboard scans even when saved limits appear unused
---

Restoring a SQLite snapshot must impose at least a full rolling 24-hour
dashboard attempt-limit hold, preserving any longer existing hold.

**Why:** A consistent backup can still predate paid attempts. Restoring its
ledger alone could grant extra starts against the shared paid API key. Restored
running/queued jobs must never resume automatically, since their spend is
unknown.

**How to apply:** Treat snapshots as historic state, not proof of unused
credits. Preserve request IDs and attempt timestamps, fail closed on missing
runtime stores, and require explicit initialization only for genuinely new
installations. Backup/restore tooling must never make an odds request.
