---
name: R2 account and test credentials
description: Use the user's separate Cloudflare account and safe R2 test path.
---

Use only the user's separate Cloudflare account for this project's R2 storage. Do not connect to or use the Cloudflare integration installed in the app.

**Why:** The user explicitly wants all R2 information and access to come from their separately created Cloudflare account, not the app integration. ShellExec also does not receive the project's shared Replit Secrets, while the managed API worker does.

**How to apply:** Keep their separate account's S3 credentials in Replit Secrets and run live R2 checks through the managed API workflow. Use ShellExec for local offline verification only; never copy secrets into command lines or logs.
