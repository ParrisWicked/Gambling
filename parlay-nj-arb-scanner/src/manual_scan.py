"""Bounded dashboard jobs. No scheduler, webhook delivery, or wager execution.

Only the authenticated API may invoke `start`. SQLite transactions serialize
reservations across API processes; the scanner's own PID lock also covers CLI
invocations. Attempts (including failures) are charged against local limits.
"""

import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .arb_alert_bot import SPORTS, init_db, runtime_path
from .store import recovery_hold
from .credit_policy import credit_status
from .spending import HANDOFF_SECONDS, BudgetBlocked, admit_locked, reconcile_dead
from .spending_status import budget_status

# Defaults only; shared limits come from ARB_SCAN_COOLDOWN_SECONDS and
# ARB_SCAN_DAILY_LIMIT and apply to dashboard, CLI and continuous scans alike.
COOLDOWN = 15 * 60
DAILY_LIMIT = 3
WINDOW = 24 * 60 * 60
TIMEOUT = 180
PROJECT = Path(__file__).resolve().parents[1]


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat() if timestamp else None


def connection():
    conn = init_db(runtime_path("ARB_DB_PATH", "arb_scanner.db"), allow_create=False)
    conn.row_factory = sqlite3.Row
    return conn


def process_birth(pid):
    """Linux process birth identity prevents a reused PID reviving an old job."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return None if stat[0] == "Z" else stat[19]
    except (OSError, IndexError):
        return None


def reconcile(conn, now):
    reconcile_dead(conn, now)
    for row in conn.execute(
        "SELECT * FROM dashboard_scan_jobs WHERE state IN ('queued','running')"
    ).fetchall():
        if not row["pid"] or process_birth(row["pid"]) != row["birth"]:
            conn.execute(
                "UPDATE dashboard_scan_jobs SET state='failed', finished=?, message=? WHERE id=?",
                (now, "Scan interrupted. Credits may have been consumed; saved results are retained.", row["id"]),
            )


def status(conn, now=None):
    now = now or time.time()
    latest = conn.execute("SELECT * FROM dashboard_scan_jobs ORDER BY started DESC LIMIT 1").fetchone()
    budget = budget_status(conn, now)
    recovering = recovery_hold(conn) > now
    job = None
    if latest:
        message = latest["message"]
        if latest["state"] == "running":
            count = conn.execute("SELECT COUNT(*) FROM scan_runs WHERE id > ?", (latest["baseline"],)).fetchone()[0]
            message = f"Scanning once: {min(count, len(SPORTS))}/{len(SPORTS)} sports saved. Discord is disabled."
        job = dict(id=latest["id"], state=latest["state"], startedAt=iso(latest["started"]),
                   finishedAt=iso(latest["finished"]), message=message)
    return dict(
        authorized=True, message=(
            "Recovery safety hold: paid scans are paused for 24 hours after restore "
            "because attempts after the snapshot may be missing. Discord is disabled."
            if recovering else "Each scan may consume paid ParlayAPI credits. Limits are shared with command-line scans. Discord is disabled."
        ),
        cooldownSeconds=budget["cooldownSeconds"], dailyLimit=budget["dailyLimit"],
        attemptsRemaining=0 if recovering else budget["scansRemaining"],
        nextAllowedAt=budget["nextAllowedAt"], job=job,
        credits=credit_status(conn, datetime.fromtimestamp(now, timezone.utc)),
        budget=budget,
    )


def scanner_locked():
    path = Path(runtime_path("ARB_LOCK_PATH", "arb_scanner.lock"))
    try:
        value = path.read_text().strip()
        if not value.isdigit() or int(value) < 1:
            return True  # Ambiguous locks fail closed.
        os.kill(int(value), 0)
        return True
    except FileNotFoundError:
        return False
    except ProcessLookupError:
        return False
    except OSError:
        return True


def reserve(conn, request_id, launch, now=None, configured=None):
    """Inject launch/clock only in offline tests, never through API arguments."""
    now = now or time.time()
    request_id = str(uuid.UUID(request_id))
    conn.execute("BEGIN IMMEDIATE")
    try:
        reconcile(conn, now)
        previous = conn.execute("SELECT id FROM dashboard_scan_jobs WHERE id=?", (request_id,)).fetchone()
        if previous:
            result = (202, status(conn, now))
        elif conn.execute("SELECT 1 FROM dashboard_scan_jobs WHERE state IN ('queued','running')").fetchone() or scanner_locked():
            result = (409, {"error": "A scanner is already running. No additional scan was started."})
        else:
            admitted = None
            if not (configured if configured is not None else os.environ.get("PARLAY_API_KEY", "").strip()):
                result = (503, {"error": "ParlayAPI is not configured. No scan was started."})
            else:
                conn.execute("SAVEPOINT admission")
                try:
                    # The same admission as CLI scans; the worker's scanner
                    # process claims this reservation instead of making another.
                    admit_locked(conn, request_id, "dashboard", now, state="queued",
                                 handoff_until=now + HANDOFF_SECONDS)
                    admitted = True
                except BudgetBlocked as exc:
                    conn.execute("ROLLBACK TO admission")
                    result = (exc.code, {"error": str(exc) + " No scan was started."})
                conn.execute("RELEASE admission")
            if admitted:
                baseline = conn.execute("SELECT COALESCE(MAX(id),0) FROM scan_runs").fetchone()[0]
                conn.execute(
                    "INSERT INTO dashboard_scan_jobs(id,started,state,message,baseline) VALUES (?,?,'queued',?,?)",
                    (request_id, now, "Waiting for the single scan worker. Discord is disabled.", baseline),
                )
                try:
                    pid = launch(request_id)
                    birth = process_birth(pid)
                    if birth is None:
                        raise RuntimeError("Worker unavailable")
                    conn.execute("UPDATE dashboard_scan_jobs SET pid=?,birth=? WHERE id=?", (pid, birth, request_id))
                except Exception:
                    conn.execute("UPDATE dashboard_scan_jobs SET state='failed',finished=?,message=? WHERE id=?",
                                 (now, "Could not start scan worker. This attempt still counts toward limits.", request_id))
                    conn.execute("UPDATE spend_scans SET state='failed',finished=? WHERE id=?", (now, request_id))
                result = (202, status(conn, now))
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise


def launch_worker(request_id):
    child = subprocess.Popen(
        [sys.executable, "-m", "src.manual_scan", "worker", "--request-id", request_id],
        cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
    )
    return child.pid


def worker(request_id):
    conn = connection()
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute("SELECT * FROM dashboard_scan_jobs WHERE id=?", (request_id,)).fetchone()
    if not row or row["state"] != "queued" or row["pid"] != os.getpid():
        conn.rollback()
        conn.close()
        return
    conn.execute("UPDATE dashboard_scan_jobs SET state='running' WHERE id=?", (request_id,))
    conn.commit()
    state = "failed"
    message = "Scan failed. Credits may have been consumed; check saved scan history."
    # Defense in depth: a fixed command and stripped webhook even if the shell
    # has a configured webhook. Never accept scanner flags from an HTTP caller.
    env = {**os.environ, "DISCORD_WEBHOOK_URL": "", "PYTHONUNBUFFERED": "1"}
    try:
        result = subprocess.run(
            [sys.executable, "src/arb_alert_bot.py", "--once", "--no-alerts", "--dashboard-job", request_id],
            cwd=PROJECT, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=False,
        )
        runs = conn.execute("SELECT status FROM scan_runs WHERE id > ?", (row["baseline"],)).fetchall()
        if result.returncode == 0 and len(runs) == len(SPORTS) and all(r["status"] == "ok" for r in runs):
            state, message = "succeeded", "One scan completed. Saved results refreshed. No Discord alerts were sent."
        elif runs:
            message = "Scan completed with errors or partial results. Check saved scan history; credits may have been consumed."
    except subprocess.TimeoutExpired:
        message = "Scan stopped after the three-minute time limit. Partial results are retained; credits may have been consumed."
    except OSError:
        message = "Scanner process could not start. Check the server configuration."
    finally:
        conn.execute("UPDATE dashboard_scan_jobs SET state=?,message=?,finished=? WHERE id=?",
                     (state, message, time.time(), request_id))
        conn.commit()
        conn.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["status", "start", "worker"])
    parser.add_argument("--request-id")
    args = parser.parse_args()
    if args.action == "worker":
        worker(str(uuid.UUID(args.request_id)))
        return
    conn = connection()
    try:
        if args.action == "start":
            code, data = reserve(conn, args.request_id, launch_worker)
        else:
            conn.execute("BEGIN IMMEDIATE")
            reconcile(conn, time.time())
            data, code = status(conn), 200
            conn.commit()
        print(json.dumps({"code": code, "data": data}))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
