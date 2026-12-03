---
name: Credit reserve trust after partial scans
description: Why partial quota snapshots cannot clear failed-scan spending uncertainty
---

A failed or interrupted paid scan must not regain credit-reserve eligibility
merely because it saved some sport results after starting. Trustworthy quota
must be newer than the failed attempt's end; an unknown end fails closed.

**Why:** A later sport can spend credits and then time out before saving its
response. Earlier saved quota overstates the final balance even though it was
recorded after the job began. Admission based only on the job's start misses
that unrecorded spending.

**How to apply:** Keep partial-failure credit admission conservative, preserve
accepted request-ID replay, and use offline fixtures that model saved partial
results followed by an unsaved paid request. Do not fetch quota automatically
to resolve the uncertainty.
