---
name: Manual scan access dependency
description: Why the paid dashboard scan must remain locked until real server-side access controls are connected.
---

Paid dashboard scans must fail closed while sign-in/access controls are absent.
Only verified server middleware may grant scan permission; request headers,
browser state, and API-key presence are not proof of authorization.

**Why:** The manual-scan work depends on the separate access-control work.
Making the action usable anonymously would allow visitors to spend the owner's
paid API credits.

**How to apply:** Connect the documented server-side capability as part of
sign-in, including an explicit owner/operator permission check. Do not add a
temporary public bypass to test the button.

Paid scans are owner-only, with the owner identified by their verified primary
sign-in email. Do not auto-promote the first person who signs up.

**Why:** The user approved connecting sign-in and supplied the owner identity
so other signed-in accounts cannot spend the shared API credits.

**How to apply:** Keep owner identity in environment configuration, never in
agent memory. Missing ownership configuration must deny access.
