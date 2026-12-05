---
name: Temporary workflow cleanup
description: How one-off workflow configuration can affect the project's run button
---

Configuring and removing a temporary workflow may remove the existing
`runButton` setting from `.replit`. Check the working tree after cleanup and
restore unrelated settings through Replit's `.replit` validation flow.

**Why:** A temporary operator-only recovery command changed `.replit` even
though the workflow itself was removed.

**How to apply:** After any temporary workflow is removed, inspect `.replit`
and `git status`; restore unrelated workflow settings before finishing.
