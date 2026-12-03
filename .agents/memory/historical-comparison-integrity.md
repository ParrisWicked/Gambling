---
name: Historical comparison integrity
description: Why saved cash and exchange comparisons must not be enriched with later quotes
---

Keep every comparison's alternative book quotes tied to its original capture,
not the newest snapshot of the same event. Leave missing historical alternatives
unavailable rather than reconstructing them from newer data.

**Why:** Earlier scanner releases retained detected opportunities, not all
bookmaker quotes. Mixing later prices with an older hedge's stakes and exchange
leg would imply an opportunity that may never have existed at one time.

**How to apply:** Any new spreadsheet, export, historical enrichment or event
detail must preserve the original comparison's capture provenance. Event/team
identity alone is insufficient to join price history.
