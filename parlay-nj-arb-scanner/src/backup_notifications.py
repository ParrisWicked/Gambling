"""Opt-in backup alerts from offline health evidence; never scans or copies data."""

import argparse
import fcntl
import json
import math
import os
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .arb_alert_bot import runtime_path
from .backup_health import backup_health
from .store_backup import staged_file, sync_directory

POLL_SECONDS = 60
RETRY_SECONDS = 300
MESSAGES = {
    "missing": "Scanner backup warning: no verified off-machine backup is recorded.",
    "stale": "Scanner backup warning: the verified off-machine backup is overdue.",
    "verification-failed": "Scanner backup warning: backup verification failed. Do not rely on the latest attempt.",
    "storage-copy-failed": "Scanner backup warning: the latest private storage copy could not be confirmed.",
    "unavailable": "Scanner backup warning: backup health evidence is unavailable.",
    "healthy": "Scanner backup recovered: a recent off-machine backup passed verification.",
}
WATCHDOG_MESSAGES = {
    "unavailable": "Scanner API warning: the independent watchdog could not confirm API availability. Backup scheduling may be stopped.",
    "healthy": "Scanner API recovered: the independent watchdog confirmed API availability. This does not verify backup health.",
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def https_url(value):
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.fragment):
        raise ValueError("A direct HTTPS endpoint is required.")
    return value


def send_webhook(destination, message):
    """Discord-compatible JSON; never serialize health evidence or raw errors."""
    request = urllib.request.Request(
        https_url(destination),
        data=json.dumps({"content": message, "allowed_mentions": {"parse": []}}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    # Do not forward a credential-bearing webhook to a redirect destination.
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
        if not 200 <= response.status < 300:
            raise RuntimeError("Notification was not accepted.")


def write_state(path, record):
    temporary = staged_file(path.parent)
    try:
        temporary.write_text(json.dumps(record, allow_nan=False))
        with temporary.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def read_state(path, messages):
    try:
        with path.open() as handle:
            record = json.loads(handle.read(4097))
    except FileNotFoundError:
        return {"format": 1, "delivered": None, "retryAfter": 0}
    if (record.get("format") != 1 or record.get("delivered") not in (None, *messages)
            or type(record.get("retryAfter")) not in (int, float)
            or not math.isfinite(record["retryAfter"]) or record["retryAfter"] < 0):
        raise ValueError("Invalid notification state.")
    return record


def notify(state, state_file, destination, *, messages=MESSAGES, now=None, send=send_webhook):
    """Persist delivery dedup across restarts; retry only after a bounded cooldown.

    At-least-once delivery: a crash after provider acceptance but before the final
    fsync can duplicate one message. Never claim exactly-once webhook delivery.
    """
    if state not in messages:
        state = "unavailable"
    now = time.time() if now is None else now
    path = Path(state_file)
    # The parent must already exist on persistent operator-controlled storage.
    fd = os.open(str(path) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "w") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        record = read_state(path, messages)
        if record["delivered"] == state:
            return "unchanged"
        if state == "healthy" and record["delivered"] is None:
            write_state(path, {"format": 1, "delivered": "healthy", "retryAfter": 0})
            return "initial-healthy"
        if now < record["retryAfter"]:
            return "retry-pending"
        # Persist throttling before I/O, including process crashes/timeouts.
        record["retryAfter"] = now + RETRY_SECONDS
        write_state(path, record)
        try:
            send(destination, messages[state])
        except Exception:
            return "delivery-failed"
        write_state(path, {"format": 1, "delivered": state, "retryAfter": 0})
        return "delivered"


def check_once(*, send=send_webhook):
    # Separate opt-in: never reuse the scanner's observation-alert destination.
    if os.environ.get("ARB_BACKUP_ALERTS_ENABLED") != "true":
        return "disabled"
    destination = https_url(os.environ.get("ARB_BACKUP_ALERT_WEBHOOK_URL", ""))
    database = runtime_path("ARB_DB_PATH", "arb_scanner.db")
    state_file = database + ".notifications.json"
    health = backup_health(database)
    return notify(health["state"], state_file, destination, send=send)


def report(result):
    # Only fixed text; no exception objects, endpoints, filesystem or evidence.
    if result == "delivery-failed":
        print("Operator notification delivery failed; retry is scheduled.", file=sys.stderr, flush=True)
    elif result == "delivered":
        print("Operator notification accepted.", flush=True)


def run_loop(check, *, sleep=time.sleep):
    while True:
        try:
            report(check())
        except Exception:
            print("Operator notification check failed; check configuration and private state access.",
                  file=sys.stderr, flush=True)
        sleep(POLL_SECONDS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("once", "schedule"))
    args = parser.parse_args()
    if args.action == "schedule":
        run_loop(check_once)
    else:
        try:
            result = check_once()
            report(result)
            if result == "delivery-failed":
                parser.exit(1)
            print("Backup notification check completed (" + result + ").")
        except Exception:
            parser.exit(1, "Backup notification check failed; check configuration and private state access.\n")


if __name__ == "__main__":
    main()
