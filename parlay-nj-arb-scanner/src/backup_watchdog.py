"""Independent API watchdog. Run on another always-on host, not beside the API."""

import argparse
import json
import os
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .backup_notifications import (
    NoRedirect, WATCHDOG_MESSAGES, https_url, notify, report, run_loop, send_webhook,
)

DEADMAN_MONITOR_MESSAGES = {
    # Configure these fixed, sanitized messages in the independent check-in service.
    "missed": "Scanner watchdog warning: independent watchdog check-ins have stopped.",
    "recovered": "Scanner watchdog recovered: independent watchdog check-ins resumed.",
}


def api_available(url):
    # Only the public liveness route; never sign in, request odds or fetch history.
    parsed = urlsplit(https_url(url))
    if parsed.path != "/api/healthz" or parsed.query:
        raise ValueError("Only the public API health endpoint is allowed.")
    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
            body = response.read(1025)
            return (response.status == 200 and len(body) <= 1024
                    and json.loads(body) == {"status": "ok"})
    except Exception:
        return False


def send_heartbeat(destination):
    """Register liveness with an independent dead-man service; send no app data."""
    request = urllib.request.Request(https_url(destination), method="GET")
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=10) as response:
        # Bound and discard provider output. It may contain private server details.
        response.read(1025)
        if not 200 <= response.status < 300:
            raise RuntimeError("Watchdog heartbeat was not accepted.")


def check_once(*, probe=api_available, send=send_webhook, heartbeat=send_heartbeat):
    if os.environ.get("ARB_WATCHDOG_ENABLED") != "true":
        return "disabled"
    destination = https_url(os.environ.get("ARB_WATCHDOG_WEBHOOK_URL", ""))
    url = https_url(os.environ.get("ARB_WATCHDOG_HEALTH_URL", ""))
    parsed = urlsplit(url)
    if parsed.path != "/api/healthz" or parsed.query:
        raise ValueError("Only the public API health endpoint is allowed.")
    state_file = Path(os.environ["ARB_WATCHDOG_STATE_FILE"])
    if not state_file.is_absolute():
        raise ValueError("Independent watchdog state must have an absolute persistent location.")
    state = "healthy" if probe(url) else "unavailable"
    result = notify(state, state_file, destination, messages=WATCHDOG_MESSAGES, send=send)
    # This URL belongs to a different service and recipient than the API alert
    # webhook. The remote service detects silence and owns missed/recovery alerts.
    if os.environ.get("ARB_WATCHDOG_HEARTBEAT_ENABLED") == "true":
        heartbeat(https_url(os.environ.get("ARB_WATCHDOG_HEARTBEAT_URL", "")))
    return result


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
            print("Independent watchdog check completed (" + result + ").")
        except Exception:
            parser.exit(1, "Independent watchdog check failed; check configuration and private state access.\n")


if __name__ == "__main__":
    main()
