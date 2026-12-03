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


def check_once(*, probe=api_available, send=send_webhook):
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
    return notify(state, state_file, destination, messages=WATCHDOG_MESSAGES, send=send)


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
