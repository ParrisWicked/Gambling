---
name: Shared spending ledger rules
description: Safety constraints for the single spending authority used by every paid scan entry point
---
- Every paid provider request is recorded before network I/O. Failed or interrupted requests keep their reserved allowance and make the saved balance unverified until an operator records an audited reconciliation; nothing ever queries the balance automatically.
- The dashboard must not get a second allowance or a bypass: its launched scanner claims the API's reservation by verifying its parent process. Never add a CLI "budget approved" flag.
- Reconciliation replaces monthly totals and balance evidence only; it never resets cooldowns or rolling-day limits. A checkpoint observed before the last restore is untrusted.
- Dead-process cleanup must commit on its own, before the operator observes usage; otherwise a rejected checkpoint rolls the cleanup back and recovery deadlocks.
**Why:** task requirements to fail closed on uncertain spending; restores cannot prove monthly usage; a review caught the cleanup deadlock.
**How to apply:** any new paid provider (e.g. Gemini) uses the same reserve/settle path with limits defaulting to 0.
