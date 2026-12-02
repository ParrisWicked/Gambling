---
name: ParlayAPI Python SDK usage
description: Version-specific odds request parameters and quote timestamp fields for the ParlayAPI Python SDK.
---

For `parlay-api` 0.3.3, construct the client with `ParlayAPI(api_key=..., timeout=30)` and call `odds()` with `regions`, `markets`, `bookmakers`, and `odds_format`. The SDK's `odds()` method does not accept `include_live`; the API excludes in-progress games by default. Game-line quote timestamps are available as `bookmakers[].last_update` and, more specifically, `markets[].last_update`. Quota fields include `requests_used`, `requests_remaining`, and `requests_last`.

**Why:** The release source included an unsupported `include_live=False` keyword, which caused every live odds request to fail before reaching the API.

**How to apply:** Check the pinned SDK's own method signature before copying API examples into a scanner; rely on the documented server default for pre-game filtering, and retain a local future-event guard.
