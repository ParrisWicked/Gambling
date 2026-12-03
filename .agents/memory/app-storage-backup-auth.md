---
name: App Storage sidecar SDK compatibility
description: Why the backup transport uses the GCS SDK 7 line with Replit sidecar credentials
---

Keep the backup transport on the GCS SDK 7 line unless a newer major is
explicitly checked against Replit's sidecar authentication.

**Why:** SDK 9 accepted the documented sidecar credential configuration but
failed bucket listing while trying to discover a Google project ID. The same
configuration worked with SDK 7. The sidecar setup intentionally has no
ordinary Google project ID; do not work around this by asking for service keys.

**How to apply:** When upgrading the SDK, test a private upload, download and
listing in this environment, not just compilation. Preserve the platform's
sidecar credential setup and keep diagnostic output free of credential-bearing
SDK error objects.
