"""Shared spending authority for every paid provider request.

Dashboard, one-shot CLI and continuous scans all admit through this module and
record each provider request in SQLite before any network I/O. No write
transaction is held while a request is in flight. Nothing here queries a
provider balance; operators reconcile explicitly (see SPENDING.md).

Run `python -m src.spending status` to view budgets or
`python -m src.spending reconcile ...` to record an audited provider check.
"""

import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone

from .arb_alert_bot import SPORTS, extract_quota_metrics, init_db, is_valid_number, runtime_path
from .credit_policy import credit_status
from .spending_quota import quota_evidence
from .spending_status import ACTIVE, PROVIDERS, birth, budget_status, has_schema, month, provider_status, settings

# How long a dashboard worker has to claim its admitted reservation.
HANDOFF_SECONDS = 60


class BudgetBlocked(RuntimeError):
    """Raised before any provider request when spending is not permitted."""

    budget_blocked = True

    def __init__(self, message, code=409):
        super().__init__(message)
        self.code = code


def reconcile_dead(conn, now):
    """Close reservations whose process ended. Requests it had in flight become
    'uncertain': they may have spent credits and block until reconciliation."""
    rows = conn.execute(
        "SELECT id,state,pid,birth,handoff_until FROM spend_scans WHERE state IN ('queued','running')"
    ).fetchall()
    for scan_id, state, pid, pid_birth, handoff in rows:
        if state == "queued" and not pid:
            if handoff is not None and handoff >= now:
                continue
        elif pid and birth(pid) == pid_birth:
            continue
        conn.execute("UPDATE spend_scans SET state='failed', finished=? WHERE id=?", (now, scan_id))
        conn.execute(
            "UPDATE spend_requests SET state='uncertain', finished=? WHERE scan_id=? AND state='in_flight'",
            (now, scan_id),
        )


def close_dead(conn, clock=time.time):
    """Persist dead-process cleanup in its own committed transaction, so a later
    rejected admission or reconciliation cannot roll it back."""
    _transaction(conn, lambda: reconcile_dead(conn, clock()))


def _scan_reservation(config):
    requests = len(SPORTS)
    return requests, max(config["scan_credits"], requests * config["per_request"])


def admit_locked(conn, scan_id, source, now, *, state="running", handoff_until=None):
    """Caller holds BEGIN IMMEDIATE. Reserve one scan or raise BudgetBlocked."""
    if not has_schema(conn):
        raise BudgetBlocked("Spending schema is missing. Run the offline migration first.", 503)
    reconcile_dead(conn, now)
    budget = budget_status(conn, now)
    if budget["blocked"]:
        recovery_hold_until = budget["recoveryHoldUntil"]
        code = 429 if recovery_hold_until else 409
        message = budget["message"]
        if recovery_hold_until:
            message += f" Paid scans may resume after {recovery_hold_until}."
        raise BudgetBlocked(message, code)
    credits = credit_status(conn, datetime.fromtimestamp(now, timezone.utc))
    if credits["blocked"]:
        raise BudgetBlocked(credits["message"])
    config = settings()
    requests, reserved = _scan_reservation(config)
    pid = os.getpid() if state == "running" else None
    conn.execute(
        """INSERT INTO spend_scans(id,source,started,state,pid,birth,requests_reserved,
           credits_reserved,handoff_until) VALUES (?,?,?,?,?,?,?,?,?)""",
        (scan_id, source, now, state, pid, birth(pid) if pid else None, requests, reserved, handoff_until),
    )
    after = provider_status(conn, "parlay", now, config)
    if after["blocked"]:
        raise BudgetBlocked(
            f"Reserving this scan ({requests} requests, {reserved} credits) would exceed the monthly allowance. {after['message']}"
        )


def _transaction(conn, work):
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = work()
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise


class ScanBudget:
    """One admitted scan. Every provider request is checked and recorded."""

    def __init__(self, conn, scan_id, clock=time.time):
        self.conn, self.scan_id, self.clock = conn, scan_id, clock
        self.failed = False

    @classmethod
    def admit(cls, conn, source="cli", clock=time.time):
        scan_id = str(uuid.uuid4())
        close_dead(conn, clock)
        _transaction(conn, lambda: admit_locked(conn, scan_id, source, clock()))
        return cls(conn, scan_id, clock)

    @classmethod
    def claim_dashboard(cls, conn, job_id, clock=time.time):
        """Only the dashboard worker that launched this process may claim it."""
        job_id = str(uuid.UUID(job_id))
        parent = os.getppid()

        def claim():
            now = clock()
            row = conn.execute(
                """SELECT 1 FROM spend_scans WHERE id=? AND source='dashboard' AND state='queued'
                   AND pid IS NULL AND handoff_until>=?""", (job_id, now)
            ).fetchone()
            job = conn.execute(
                "SELECT pid,birth FROM dashboard_scan_jobs WHERE id=? AND state='running'", (job_id,)
            ).fetchone()
            if not row or not job or job[0] != parent or birth(parent) != job[1]:
                raise BudgetBlocked("No admitted dashboard reservation belongs to this process.")
            conn.execute("UPDATE spend_scans SET state='running',pid=?,birth=? WHERE id=?",
                         (os.getpid(), birth(os.getpid()), job_id))

        _transaction(conn, claim)
        return cls(conn, job_id, clock)

    def _reserve(self, provider, credits, tokens):
        conn, now = self.conn, self.clock()
        scan = conn.execute(
            "SELECT state,pid,requests_reserved,credits_reserved FROM spend_scans WHERE id=?", (self.scan_id,)
        ).fetchone()
        if not scan or scan[0] != "running" or scan[1] != os.getpid():
            raise BudgetBlocked("This scan no longer holds a spending reservation.")
        if self.failed:
            raise BudgetBlocked("An earlier request in this scan failed; its spending is unverified.")
        used = conn.execute(
            "SELECT COUNT(*),COALESCE(SUM(COALESCE(actual_credits,credits)),0) FROM spend_requests WHERE scan_id=?",
            (self.scan_id,),
        ).fetchone()
        if used[0] + 1 > scan[2] or used[1] + credits > scan[3]:
            raise BudgetBlocked("This scan's reserved request/credit allowance is exhausted.")
        status = provider_status(conn, provider, now)
        if status["blocked"]:
            raise BudgetBlocked(status["message"])
        if provider == "parlay":
            remaining, recorded, unknown = quota_evidence(conn, ignore_scan=self.scan_id)
            policy = credit_status(conn, datetime.fromtimestamp(now, timezone.utc))
            reserve, max_age = policy["reserveThreshold"], policy["maxAgeSeconds"]
            if (unknown or not isinstance(remaining, int) or remaining < 0 or recorded is None
                    or not 0 <= now - recorded.timestamp() < max_age):
                raise BudgetBlocked("Saved provider balance is missing, outdated or unverified; request not sent.")
            if remaining - credits < reserve:
                raise BudgetBlocked(f"Request would take {remaining} saved credits below the {reserve}-credit reserve.")
        request_id = str(uuid.uuid4())
        conn.execute(
            """INSERT INTO spend_requests(id,scan_id,provider,created,state,credits,tokens)
               VALUES (?,?,?,?,'in_flight',?,?)""", (request_id, self.scan_id, provider, now, credits, tokens),
        )
        return request_id

    def parlay_odds(self, client, sport, **kwargs):
        credits = settings()["per_request"]
        request_id = _transaction(self.conn, lambda: self._reserve("parlay", credits, 0))
        # The SDK keeps the previous response's quota after a failure; clear it
        # so stale headers can never be recorded as this request's balance.
        if hasattr(client, "_last_quota"):
            client._last_quota = None
        else:
            try:
                client.last_quota = None
            except AttributeError:
                pass
        try:
            result = client.odds(sport, **kwargs)
        except BaseException:
            self.failed = True
            _transaction(self.conn, lambda: self.conn.execute(
                "UPDATE spend_requests SET state='failed',finished=? WHERE id=?", (self.clock(), request_id)))
            raise
        quota = getattr(client, "last_quota", None)
        cost = getattr(quota, "requests_last", None)
        _, remaining = extract_quota_metrics(client)
        _transaction(self.conn, lambda: self.conn.execute(
            """UPDATE spend_requests SET state='succeeded',finished=?,actual_credits=?,remaining=?
               WHERE id=?""",
            (self.clock(), int(cost) if is_valid_number(cost) and cost >= 0 else None,
             remaining if isinstance(remaining, int) and remaining >= 0 else None, request_id),
        ))
        return result

    def finish(self):
        state = "failed" if self.failed else "completed"
        _transaction(self.conn, lambda: self.conn.execute(
            "UPDATE spend_scans SET state=?,finished=? WHERE id=? AND state='running'",
            (state, self.clock(), self.scan_id)))


def reserve_request(conn, provider, *, tokens=0, credits=0, clock=time.time):
    """Bounded standalone reservation for future non-scan providers (e.g. Gemini).
    Disabled providers (monthly limit 0, the default) always block."""
    if provider not in PROVIDERS:
        raise ValueError("Unknown provider.")

    def work():
        status = provider_status(conn, provider, clock())
        if status["blocked"]:
            raise BudgetBlocked(status["message"])
        for unit, amount in (("requests", 1), ("credits", credits), ("tokens", tokens)):
            limit = status[unit + "Limit"]
            if limit and status[unit + "Used"] + status[unit + "Reserved"] + amount > limit:
                raise BudgetBlocked(f"The {provider} monthly {unit} allowance would be exceeded.")
        request_id = str(uuid.uuid4())
        conn.execute("""INSERT INTO spend_requests(id,provider,created,state,credits,tokens)
                        VALUES (?,?,?,'in_flight',?,?)""", (request_id, provider, clock(), credits, tokens))
        return request_id

    return _transaction(conn, work)


def settle_request(conn, request_id, *, succeeded, actual_tokens=None, actual_credits=None, clock=time.time):
    _transaction(conn, lambda: conn.execute(
        """UPDATE spend_requests SET state=?,finished=?,actual_tokens=?,actual_credits=?
           WHERE id=? AND state='in_flight'""",
        ("succeeded" if succeeded else "failed", clock(), actual_tokens, actual_credits, request_id)))


def record_reconciliation(conn, provider, *, observed, requests, credits, tokens=0, remaining=None,
                          evidence, clock=time.time):
    """Audited operator checkpoint. Never resets recovery holds or active workers."""
    if provider not in PROVIDERS:
        raise ValueError("Unknown provider.")
    if not evidence or not evidence.strip():
        raise ValueError("Describe where the provider usage was verified (--evidence).")
    for name, value in (("requests", requests), ("credits", credits), ("tokens", tokens)):
        if not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a whole number of at least 0.")
    if provider == "parlay" and (not isinstance(remaining, int) or remaining < 0):
        raise ValueError("Parlay reconciliation requires the remaining credit balance.")

    # Interrupted work gets its (committed) end time first; the operator's
    # observation must come after it, which `status` lets them see beforehand.
    close_dead(conn, clock)

    def work():
        now = clock()
        if not 0 < observed <= now:
            raise ValueError("Observation time must be in the past.")
        if month(observed) != month(now):
            raise ValueError("Reconcile with usage observed during the current UTC month.")
        if conn.execute("SELECT 1 FROM spend_scans WHERE state IN " + str(ACTIVE)).fetchone() or conn.execute(
                "SELECT 1 FROM spend_requests WHERE state='in_flight'").fetchone():
            raise ValueError("A scan or request is active. Reconcile after it ends.")
        latest = conn.execute(
            """SELECT MAX(t) FROM (SELECT MAX(COALESCE(finished,created)) t FROM spend_requests WHERE provider=?
               UNION ALL SELECT MAX(COALESCE(finished,started)) FROM spend_scans)""", (provider,)
        ).fetchone()[0]
        if latest and observed < latest:
            raise ValueError("Observe provider usage after the last recorded request/scan ended.")
        legacy = conn.execute("SELECT COALESCE(MAX(id),0) FROM scan_runs").fetchone()[0]
        conn.execute(
            """INSERT INTO spend_reconciliations(provider,recorded,observed,month,requests,credits,tokens,
               remaining,evidence,legacy_scan_id) VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (provider, now, observed, month(now), requests, credits, tokens, remaining, evidence.strip()[:500], legacy),
        )

    _transaction(conn, work)


def _connection():
    return init_db(runtime_path("ARB_DB_PATH", "arb_scanner.db"), allow_create=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Shared scan budgets (no provider requests are made).")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("status")
    rec = sub.add_parser("reconcile", help="Record provider usage you verified yourself")
    rec.add_argument("--provider", choices=PROVIDERS, default="parlay")
    rec.add_argument("--observed-at", required=True, help="ISO time you read the provider's usage page")
    rec.add_argument("--requests-used", type=int, required=True, help="Requests used this UTC month")
    rec.add_argument("--credits-used", type=int, required=True, help="Credits used this UTC month")
    rec.add_argument("--tokens-used", type=int, default=0)
    rec.add_argument("--remaining", type=int, help="Remaining credit balance shown by the provider")
    rec.add_argument("--evidence", required=True, help="Where/how you verified these numbers")
    rec.add_argument("--confirm", action="store_true", required=True)
    args = parser.parse_args(argv)
    conn = _connection()
    try:
        close_dead(conn)  # Status also closes interrupted scans before you observe usage.
        latest = conn.execute(
            """SELECT MAX(t) FROM (SELECT MAX(COALESCE(finished,created)) t FROM spend_requests
               UNION ALL SELECT MAX(COALESCE(finished,started)) FROM spend_scans)"""
        ).fetchone()[0]
        if args.action == "reconcile":
            observed = datetime.fromisoformat(args.observed_at.replace("Z", "+00:00"))
            if observed.tzinfo is None:
                parser.error("--observed-at must include a timezone, e.g. 2026-12-02T15:00:00-05:00")
            record_reconciliation(conn, args.provider, observed=observed.timestamp(),
                                  requests=args.requests_used, credits=args.credits_used,
                                  tokens=args.tokens_used, remaining=args.remaining, evidence=args.evidence)
        print(json.dumps({"budget": budget_status(conn), "credits": credit_status(conn),
                          "observeProviderUsageAfter": datetime.fromtimestamp(latest, timezone.utc).isoformat()
                          if latest else None}, indent=2))
    except ValueError as exc:
        print(f"Not recorded: {exc}", file=sys.stderr)
        return 2
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
