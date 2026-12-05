# Operator backup notifications (off until approved)

**No destination is enabled by this change.** Before enabling either sender,
obtain the operator's explicit approval of the destination, the fixed messages,
and whether backup alerts, independent uptime alerts, or both may be sent.
Do not assume an existing observation/Discord webhook is approved for this use.
Keep webhook URLs in secret storage, never in chat, Git, command arguments or
logs. No test message is sent automatically.

## What runs while the dashboard is closed

The API supervises a separate, opt-in Python notification process every 60
seconds, independent of the backup upload loop. It reads only `backup_health`
metadata from the same configured store as `store_backup_remote`. It never
requests odds, opens SQLite, reads observations, copies backups, or restores data.

It sends a fixed message on entry into each of **missing**, **stale**,
**verification-failed**, **storage-copy-failed**, and **unavailable**. Staleness
uses the configured backup interval plus the existing five-minute grace.
A new verified successful backup clears a failure; an attempted/partial upload
does not. A fixed recovery message is sent after a previously delivered incident
returns to healthy. Healthy first startup is silent.

All messages are literals in `src/backup_notifications.py`: no timestamps, paths,
object names, credentials, provider errors, manifests, quota or observations are
included. The only transmitted JSON fields are `content` and an empty
`allowed_mentions.parse` list. Use a direct HTTPS endpoint that accepts this
Discord-compatible JSON and returns 2xx on acceptance. Redirects are refused.

### Enable only after approval

Set the following on the API host using its environment/secret controls:

| Setting | Value |
| --- | --- |
| `ARB_BACKUP_ALERTS_ENABLED` | `true` (only this exact value opts in) |
| `ARB_BACKUP_ALERT_WEBHOOK_URL` | The approved HTTPS webhook, stored as a secret |

Restart the API after configuration. To disable, remove/set the opt-in flag to
`false` and restart. No fallback to observation-alert configuration exists.
An offline operator check is also available from this directory:

```sh
python -m src.backup_notifications once
```

When enabled this command **can send** a real message. When disabled it does not
read health, write state, or contact any endpoint.

Dedup state lives next to the configured database with a `.notifications.json`
suffix and a separate lock; both must remain on the persistent shared local
filesystem, outside Git and app images. State contains only delivered state and
retry time, never the destination or evidence. Concurrent checks use a lease.
Repeat checks and restarts do not resend an unchanged delivered state. Delivery
failure is retried after five minutes and does not mark the alert delivered;
recovery delivery failures also retry. New states send immediately unless a
failed send is still cooling down.

Delivery is **at least once**, not exactly once: if acceptance succeeds and the
process crashes before saving its acknowledgment, one duplicate is possible.
If the host loses its dedup state, an active incident is sent again. Corrupt or
unwritable dedup state fails closed with a generic local diagnostic; repair it
offline instead of silently resetting it every minute. For an approved
destination change, stop the sender and archive its dedup state privately before
restarting, so a current incident is delivered to the new recipient.

## Downtime needs an independent watchdog

**Neither the dashboard nor an API-supervised worker can report when the API
or its host is stopped.** The worker above is not an uptime guarantee. A healthy
record proves the last verified copy, not that a remote object still exists.

`src/backup_watchdog.py` is a separate executable for a different, always-on host
or independently managed scheduler. It must not depend on this app's process,
host, storage sidecar, or lifecycle. Do not configure it as another child of this
API or claim a second workflow in the same sleeping workspace covers downtime.
It needs Python's standard library and this source package, **not** the scanner
database, App Storage credentials, Clerk credentials or an odds API key.

After approval, configure on that independent host:

| Setting | Value |
| --- | --- |
| `ARB_WATCHDOG_ENABLED` | `true` |
| `ARB_WATCHDOG_HEALTH_URL` | The operator-confirmed published API URL ending exactly in `/api/healthz` |
| `ARB_WATCHDOG_WEBHOOK_URL` | Its explicitly approved HTTPS destination, stored as a secret |
| `ARB_WATCHDOG_STATE_FILE` | An absolute private persistent filename ending in `.notifications.json`, outside the application data |

Use the actual published URL supplied by the operator; do not use a development
preview URL or guess a hostname. Run from this directory on the independent host:

```sh
python -m src.backup_watchdog schedule
```

Alternatively invoke `python -m src.backup_watchdog once` every minute using the
independent host's scheduler, with a stable working directory and persistent
state location. Run under a restricted operator account; the state parent must
already exist and be private. Supervise/restart that process independently too.
No watchdog is provisioned or enabled by this change.

It probes only the public liveness endpoint (10-second timeout, no redirects,
bounded response, exact `{"status":"ok"}` JSON). Timeout, non-200, sign-in HTML,
invalid JSON, or redirect counts as unavailable. The first failed probe sends
one generic outage notification; successful liveness sends one recovery.
It uses the same durable deduplication and retry rules but separate state and
opt-in. API recovery explicitly **does not** claim backup recovery. This detects
API availability, not an upload worker hang; backup staleness is detected by the
API's metadata worker while the API is running.

### Detect when the independent watchdog itself goes silent

The API outage webhook above cannot report that the independent watchdog or its
scheduler has stopped. To detect that separate failure, the watchdog can check in
to an independently operated dead-man monitoring service after each completed
API check. This check-in is sent even when the API probe fails: an API outage uses
the API alert destination, while a missing check-in means the watchdog or its
scheduler stopped making progress. The watchdog does not send API status, backup
health, observations, object names, timestamps, or credentials to the check-in
service.

This is a separate, opt-in destination. It must be approved independently from
the API outage webhook. Configure the dead-man service to alert a separately
approved recipient after three consecutive missed one-minute check-ins and to
send a recovery notification when check-ins resume. Use these fixed messages in
that service:

- Missed: `Scanner watchdog warning: independent watchdog check-ins have stopped.`
- Recovered: `Scanner watchdog recovered: independent watchdog check-ins resumed.`

On the independent watchdog host, configure:

| Setting | Value |
| --- | --- |
| `ARB_WATCHDOG_HEARTBEAT_ENABLED` | `true` (only this exact value opts in) |
| `ARB_WATCHDOG_HEARTBEAT_URL` | The dead-man service's approved HTTPS check-in URL, stored as a secret |

The heartbeat uses an HTTPS GET with a 10-second timeout, refuses redirects,
discards a bounded response, and sends no request body. Keep this URL separate
from `ARB_WATCHDOG_WEBHOOK_URL`; do not reuse an API-alert, backup-alert, or
observation webhook. When disabled or unset, no heartbeat endpoint is contacted.
No monitor, recipient, or outbound destination is provisioned by this change.

### Commissioning after destination approval

1. Confirm each webhook/check-in recipient and review its fixed message text.
2. Verify normal backup health on the API host without requesting odds.
3. On the independent host, run the watchdog once and confirm healthy startup is
   silent. Use a controlled dead-man check-in endpoint to confirm check-ins arrive;
   separately pause the scheduler in a controlled drill and verify the missed and
   recovered messages at the monitoring service. Use a controlled unreachable API
   endpoint to verify the API outage message remains distinct.
4. In an approved maintenance window, stop the API and confirm a single outage
   notification, then restart it and confirm one recovery notification. Repeated
   checks and a watchdog restart must not repeat the same delivered incident.
5. Check local generic delivery diagnostics. Provider acceptance is not proof
   that a human received/read the message; a broken webhook cannot report its own
   delivery failure over that same broken channel.

Offline regression suite (all destinations and storage faked; sockets blocked):

```sh
python -m unittest discover -s tests -p 'test_backup_notifications.py' -v
```
