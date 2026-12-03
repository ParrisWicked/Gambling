"""Deterministic, owner-entered USD ledger, separate from quote observations.

Only integer cents cross the interface. No network calls or automated settlements.
"""

import hashlib
import json
import uuid
from datetime import datetime, timezone

MAX_CENTS = 10**12
KINDS = {"deposit", "withdrawal", "fee", "adjustment", "sportsbook_bet", "kalshi_fill", "settlement"}
FILLS = {"sportsbook_bet", "kalshi_fill"}
MONEY_FIELDS = ("amountCents", "feeCents", "basisCents", "proceedsCents",
                "cashDeltaCents", "realizedCents", "grossWinningsCents",
                "grossLossesCents", "principalCents")
NOTES = ("Owner-entered USD records only; not synchronized or provider-verified. "
         "Available cash, committed cost basis and realized P&L exclude hypothetical quote P&L. "
         "Tax preparation only, not a filed return or definitive tax determination.")


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def uid():
    return uuid.uuid4().hex


def now():
    return datetime.now(timezone.utc).isoformat()


def text(value, field, *, required=False, limit=1000):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError(f"{field} must be text within {limit} characters.")
    result = value.strip()
    if required and not result:
        raise ValueError(f"{field} is required.")
    return result


def cents(value, field, *, minimum=0, nullable=False):
    if value is None and nullable:
        return None
    if type(value) is not int or not minimum <= value <= MAX_CENTS:
        raise ValueError(f"{field} must be integer cents from {minimum} to {MAX_CENTS}.")
    return value


def boolean(value, field):
    if type(value) is not bool:
        raise ValueError(f"{field} requires an explicit boolean.")
    return value


def instant(value):
    raw = text(value, "Timestamp", required=True, limit=60)
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None or not 2000 <= dt.year <= 2200:
            raise ValueError()
        return dt.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        raise ValueError("Use an ISO timestamp with timezone, in years 2000–2200.") from None


def objects(conn, table):
    return [json.loads(r[0]) for r in conn.execute(f"SELECT payload FROM {table} ORDER BY rowid")]


def get_snapshot(conn):
    accounts = objects(conn, "ledger_accounts")
    by_account = {a["id"]: a for a in accounts}
    for change in objects(conn, "ledger_account_changes"):
        by_account[change["accountId"]].update(change["settings"])
    entries = objects(conn, "ledger_entries")
    by_entry = {e["id"]: e for e in entries}
    reversed_ids = {e["reversalOf"] for e in entries if e["reversalOf"]}
    for review in objects(conn, "ledger_reviews"):
        by_entry[review["entryId"]].update(
            category=review["category"], categoryReviewed=review["reviewed"])
    positions = {}
    for a in accounts:
        a.update(availableCents=0, committedCents=0, realizedCents=0,
                 openingKnown=False, warnings=[])
    for e in entries:
        e["reversed"] = e["id"] in reversed_ids
        a = by_account[e["accountId"]]
        a["availableCents"] += e["cashDeltaCents"]
        a["realizedCents"] += e["realizedCents"]
        if e["kind"] == "opening" and not e["reversed"]:
            a["openingKnown"] = True
        if e["kind"] in FILLS and not e["reversed"]:
            positions[e["id"]] = {
                "id": e["id"], "accountId": e["accountId"], "label": e["label"],
                "groupId": e["groupId"], "platform": a["platform"],
                "costCents": e["amountCents"], "remainingCents": e["amountCents"],
                "contracts": e["contracts"], "status": "open",
            }
    for e in entries:
        if e["kind"] == "settlement" and not e["reversed"]:
            p = positions[e["positionId"]]
            p["remainingCents"] -= e["basisCents"]
            p["status"] = "settled" if p["remainingCents"] == 0 else "partial"
    for p in positions.values():
        by_account[p["accountId"]]["committedCents"] += p["remainingCents"]
    for a in accounts:
        a["complete"] = a["complete"] and a["openingKnown"]
        if not a["openingKnown"]:
            a["warnings"].append("Opening balance unknown; recorded cash is incomplete.")
        if not a["complete"]:
            a["warnings"].append("Account records are incomplete; modeled allocations blocked.")
        if a["availableCents"] < 0:
            a["warnings"].append("Recorded cash is negative. Reconcile against statements.")
        a["warnings"].append("Owner-reported; not live synchronized or provider-verified.")
        if max(abs(a[k]) for k in ("availableCents", "committedCents", "realizedCents")) > 2**53 - 1:
            raise RuntimeError("Recorded totals exceed supported export range.")
    drafts = [{"id": r[0], "version": r[1], "data": json.loads(r[2])}
              for r in conn.execute("SELECT id,version,payload FROM ledger_drafts ORDER BY rowid")
              if "_postedResult" not in json.loads(r[2])]
    confirmed = {r[0] for r in conn.execute("SELECT id FROM ledger_import_posts")}
    imports = [{"id": r[0], "version": 1,
                "data": {**json.loads(r[1]), "status": "confirmed" if r[0] in confirmed else "preview"}}
               for r in conn.execute("SELECT id,payload FROM ledger_imports ORDER BY rowid")]
    return {"accounts": accounts, "entries": entries, "positions": list(positions.values()),
            "drafts": drafts, "imports": imports, "notes": NOTES}


def account_by_id(conn, account_id):
    for a in get_snapshot(conn)["accounts"]:
        if a["id"] == account_id:
            return a
    raise ValueError("Account not found.")


def empty_entry(account_id, kind, occurred, actor):
    return {
        "id": uid(), "accountId": account_id, "kind": kind, "occurredAt": instant(occurred),
        "recordedAt": now(), "actor": actor, "positionId": "", "groupId": "",
        "label": "", **dict.fromkeys(MONEY_FIELDS, 0), "contracts": 0,
        "outcome": "", "externalRef": "", "evidence": "", "note": "",
        "category": "unknown", "categoryReviewed": False, "reversalOf": "",
    }


def insert_entry(conn, e):
    conn.execute("INSERT INTO ledger_entries(id,account_id,external_ref,payload) VALUES (?,?,?,?)",
                 (e["id"], e["accountId"], e["externalRef"] or None, encode(e)))


def normalize_entry(data):
    if not isinstance(data, dict):
        raise ValueError("Transaction must be an object.")
    allowed = {"accountId", "kind", "occurredAt", "externalRef", "evidence", "note", "label",
               "groupId", "contracts", "positionId", "outcome", "category", "categoryReviewed",
               "amountCents", "feeCents", "basisCents", "proceedsCents"}
    if set(data) - allowed:
        raise ValueError("Unknown transaction fields.")
    result = {}
    for field in ("accountId", "kind"):
        result[field] = text(data.get(field), field, required=True, limit=120)
    if result["kind"] not in KINDS:
        raise ValueError("Unsupported actual transaction kind.")
    result["occurredAt"] = instant(data.get("occurredAt"))
    for field in ("externalRef", "evidence", "note", "label", "groupId", "positionId", "outcome", "category"):
        result[field] = text(data.get(field, ""), field, limit=1000 if field in ("evidence", "note") else 200)
    result["categoryReviewed"] = boolean(data.get("categoryReviewed", False), "Category reviewed")
    if not result["category"] or not result["categoryReviewed"]:
        result["category"] = "unknown"
        result["categoryReviewed"] = False
    for field in ("amountCents", "feeCents", "basisCents", "proceedsCents", "contracts"):
        result[field] = cents(data.get(field, 0), field,
                              minimum=-MAX_CENTS if field == "amountCents" and result["kind"] == "adjustment" else 0)
    return result


def post_entry(conn, data, actor):
    d = normalize_entry(data)
    input_hash = hashlib.sha256(encode(d).encode()).hexdigest()
    a = account_by_id(conn, d["accountId"])
    if d["externalRef"]:
        row = conn.execute("SELECT payload FROM ledger_entries WHERE account_id=? AND external_ref=?",
                           (a["id"], d["externalRef"])).fetchone()
        if row:
            existing = json.loads(row[0])
            if existing.get("inputHash") == input_hash:
                return {"id": existing["id"], "duplicate": True, "warnings": []}
            raise ValueError("External reference already exists with different contents; reverse/adjust it instead.")
    kind = d["kind"]
    e = empty_entry(a["id"], kind, d["occurredAt"], actor)
    e.update(d)
    e["inputHash"] = input_hash
    # No hidden monetary fields on kinds that do not use them.
    if kind not in FILLS | {"settlement"} and d["feeCents"]:
        raise ValueError("Use a separate fee entry for this transaction kind.")
    if kind != "settlement" and any(d[k] for k in ("positionId", "basisCents", "proceedsCents", "outcome")):
        raise ValueError("Settlement fields are only valid on settlement entries.")
    if kind not in FILLS and kind != "settlement" and any(d[k] for k in ("contracts", "groupId", "label")):
        raise ValueError("Position fields require an actual fill.")
    if kind == "settlement":
        snapshot = get_snapshot(conn)
        p = next((p for p in snapshot["positions"] if p["id"] == d["positionId"]), None)
        fill = next((e for e in snapshot["entries"] if e["id"] == d["positionId"]), None)
        if not p or p["accountId"] != a["id"] or not p["remainingCents"]:
            raise ValueError("Choose an open actual position in this account.")
        if d["occurredAt"] < fill["occurredAt"]:
            raise ValueError("Settlement cannot predate the actual fill.")
        basis, proceeds = d["basisCents"], d["proceedsCents"]
        if not 0 < basis <= p["remainingCents"]:
            raise ValueError("Released cost basis must be positive and within remaining basis.")
        outcome = d["outcome"]
        if outcome not in {"win", "loss", "push", "void", "partial"}:
            raise ValueError("Choose win/loss/push/void/partial.")
        if outcome != "partial" and basis != p["remainingCents"]:
            raise ValueError("Use partial when only part of the position is resolved.")
        if ((outcome in {"push", "void"} and proceeds != basis) or
                (outcome == "loss" and proceeds != 0) or (outcome == "win" and proceeds <= basis)):
            raise ValueError("Actual proceeds do not match the chosen settlement outcome.")
        if d["amountCents"] or d["contracts"]:
            raise ValueError("Settlement uses basis and proceeds, not a new stake or contract count.")
        e.update(label=p["label"], groupId=p["groupId"],
                 cashDeltaCents=proceeds - d["feeCents"],
                 realizedCents=proceeds - basis - d["feeCents"],
                 grossWinningsCents=max(0, proceeds - basis),
                 grossLossesCents=max(0, basis - proceeds), principalCents=min(basis, proceeds))
    else:
        amount = d["amountCents"]
        if (kind == "adjustment" and amount == 0) or (kind != "adjustment" and amount <= 0):
            raise ValueError("Amount must be positive; cash adjustments require a nonzero signed amount.")
        if kind in FILLS:
            expected = "sportsbook" if kind == "sportsbook_bet" else "prediction_market"
            if a["platform"] != expected or not d["label"]:
                raise ValueError("Fill requires a matching platform and an actual selection/instrument label.")
            if kind == "kalshi_fill" and (not 0 < d["contracts"] <= 10**9 or amount > d["contracts"] * 100):
                raise ValueError("Kalshi fill needs actual whole contracts and a cost at most $1 per contract.")
            if kind == "sportsbook_bet" and d["contracts"]:
                raise ValueError("Sportsbook bets do not have contract counts.")
            e.update(positionId=e["id"], cashDeltaCents=-amount - d["feeCents"],
                     realizedCents=-d["feeCents"])
        elif kind == "adjustment":
            if not d["note"]:
                raise ValueError("Cash adjustment requires a correction reason.")
            e["cashDeltaCents"] = amount
        else:
            e["cashDeltaCents"] = amount if kind == "deposit" else -amount
            if kind == "fee":
                e["feeCents"] = amount
                e["realizedCents"] = -amount
    # Once an explicit opening is present, entries before it would double-count
    # history already included in that balance.
    openings = [r for r in get_snapshot(conn)["entries"]
                if r["accountId"] == a["id"] and r["kind"] == "opening" and not r["reversed"]]
    if openings and e["occurredAt"] < openings[0]["occurredAt"]:
        raise ValueError("Transaction predates the explicit opening balance.")
    insert_entry(conn, e)
    updated = account_by_id(conn, a["id"])
    return {"id": e["id"], "duplicate": False, "warnings": updated["warnings"]}


def allocation_check(conn, data):
    allocations = data.get("allocations")
    if not isinstance(allocations, list) or not 1 <= len(allocations) <= 100:
        raise ValueError("Provide 1–100 modeled allocations.")
    totals, largest = {}, {}
    for item in allocations:
        a = account_by_id(conn, item.get("accountId"))
        amount = cents(item.get("amountCents"), "Modeled outlay", minimum=1)
        totals[a["id"]] = totals.get(a["id"], 0) + amount
        largest[a["id"]] = max(largest.get(a["id"], 0), amount)
    allowed, warnings = True, []
    for aid, total in totals.items():
        a = account_by_id(conn, aid)
        if not a["openingKnown"] or not a["complete"] or total > a["availableCents"]:
            allowed = False
            warnings.append(f"{a['name']}: incomplete records or insufficient recorded available cash.")
        violations = []
        if a["maxPositionCents"] is not None and largest[aid] > a["maxPositionCents"]:
            violations.append("position sizing limit")
        if a["maxExposureCents"] is not None and total + a["committedCents"] > a["maxExposureCents"]:
            violations.append("total exposure limit")
        if violations:
            warnings.append(f"{a['name']}: exceeds {' and '.join(violations)} ({a['limitMode']}).")
            if a["limitMode"] == "block":
                allowed = False
    warnings.append("Model only; no reservation, fill, trade or verified live balance.")
    return {"allowed": allowed, "warnings": warnings}


def apply_command(conn, action, d, actor):
    if action == "account":
        name = text(d.get("name"), "Account name", required=True, limit=120)
        platform = d.get("platform")
        if platform not in {"sportsbook", "prediction_market"}:
            raise ValueError("Select sportsbook or prediction_market.")
        opening = cents(d.get("openingCents"), "Opening balance", nullable=True)
        at, evidence = instant(d.get("occurredAt")), text(d.get("evidence", ""), "Evidence")
        aid = uid()
        a = {"id": aid, "name": name, "platform": platform, "complete": False, "statementAt": "",
             "evidence": evidence, "maxPositionCents": None, "maxExposureCents": None, "limitMode": "block",
             "actor": actor, "recordedAt": now()}
        conn.execute("INSERT INTO ledger_accounts(id,payload) VALUES (?,?)", (aid, encode(a)))
        if opening is not None:
            e = empty_entry(aid, "opening", at, actor)
            e.update(amountCents=opening, cashDeltaCents=opening, evidence=evidence)
            insert_entry(conn, e)
        return {"id": aid}
    if action == "account_update":
        a = account_by_id(conn, d.get("accountId"))
        complete = boolean(d.get("complete"), "Records complete")
        statement_at = instant(d["statementAt"]) if d.get("statementAt") else ""
        evidence = text(d.get("evidence", ""), "Statement evidence")
        if complete and (not a["openingKnown"] or not statement_at or not evidence):
            raise ValueError("Complete records require a known opening balance and dated statement evidence.")
        mode = d.get("limitMode")
        if mode not in {"warn", "block"}:
            raise ValueError("Limit mode must be warn or block.")
        settings = {"name": text(d.get("name"), "Account name", required=True, limit=120),
                    "complete": complete, "statementAt": statement_at, "evidence": evidence,
                    "limitMode": mode}
        for field in ("maxPositionCents", "maxExposureCents"):
            settings[field] = cents(d.get(field), field, minimum=1, nullable=True)
        conn.execute("INSERT INTO ledger_account_changes(account_id,payload) VALUES (?,?)",
                     (a["id"], encode({"accountId": a["id"], "settings": settings,
                                      "actor": actor, "recordedAt": now()})))
        return {"id": a["id"]}
    if action == "post":
        return post_entry(conn, d, actor)
    if action == "reverse":
        snap = get_snapshot(conn)
        e = next((e for e in snap["entries"] if e["id"] == d.get("entryId")), None)
        if not e or e["reversed"] or e["reversalOf"]:
            raise ValueError("Choose an unreversed original entry.")
        if e["kind"] in FILLS and any(r["kind"] == "settlement" and r["positionId"] == e["id"]
                                     and not r["reversed"] for r in snap["entries"]):
            raise ValueError("Reverse this fill's settlements before reversing the fill.")
        reverse = dict(e)
        reverse.pop("reversed", None)
        reverse.update(id=uid(), kind="reversal", reversalOf=e["id"], externalRef="",
                       occurredAt=instant(d.get("occurredAt")), recordedAt=now(), actor=actor,
                       note=text(d.get("note"), "Reversal reason", required=True),
                       evidence=text(d.get("evidence", ""), "Evidence"))
        if reverse["occurredAt"] < e["occurredAt"]:
            raise ValueError("A reversal cannot predate the entry being corrected.")
        for field in MONEY_FIELDS:
            reverse[field] = -e[field]
        reverse["contracts"] = -e["contracts"]
        insert_entry(conn, reverse)
        return {"id": reverse["id"]}
    if action == "classify":
        entry_id = d.get("entryId")
        if not conn.execute("SELECT 1 FROM ledger_entries WHERE id=?", (entry_id,)).fetchone():
            raise ValueError("Transaction not found.")
        reviewed = boolean(d.get("reviewed"), "Category reviewed")
        category = text(d.get("category", ""), "Tax category", limit=200)
        if not category or not reviewed or category == "unknown":
            category, reviewed = "unknown", False
        review = {"entryId": entry_id, "category": category, "reviewed": reviewed,
                  "evidence": text(d.get("evidence", ""), "Evidence"),
                  "note": text(d.get("note", ""), "Review note"), "actor": actor, "recordedAt": now()}
        conn.execute("INSERT INTO ledger_reviews(entry_id,payload) VALUES (?,?)", (entry_id, encode(review)))
        return {"id": entry_id}
    if action.startswith("draft_"):
        draft_id = d.get("id") or uid()
        version = cents(d.get("version", 0), "Draft version")
        current = conn.execute("SELECT version,payload FROM ledger_drafts WHERE id=?", (draft_id,)).fetchone()
        if action == "draft_post" and current:
            stored = json.loads(current[1])
            if "_postedResult" in stored:
                return stored["_postedResult"]
        if (current[0] if current else 0) != version or (action != "draft_save" and not current):
            raise ValueError("Draft changed or was already posted/deleted. Refresh before continuing.")
        if action == "draft_save":
            entry = d.get("entry")
            if not isinstance(entry, dict) or len(encode(entry)) > 12000:
                raise ValueError("Draft must be a transaction object within 12KB.")
            conn.execute("""INSERT INTO ledger_drafts(id,version,payload) VALUES (?,?,?)
                ON CONFLICT(id) DO UPDATE SET version=excluded.version,payload=excluded.payload""",
                         (draft_id, version + 1, encode(entry)))
            return {"id": draft_id, "version": version + 1}
        if action == "draft_post":
            result = post_entry(conn, json.loads(current[1]), actor)
            conn.execute("UPDATE ledger_drafts SET payload=? WHERE id=?",
                         (encode({"_postedResult": result}), draft_id))
        else:
            result = {"id": draft_id}
            conn.execute("DELETE FROM ledger_drafts WHERE id=?", (draft_id,))
        return result
    if action in {"import_preview", "import_confirm"}:
        from .ledger_import_export import import_command
        return import_command(conn, action, d, actor)
    if action == "allocation_check":
        return allocation_check(conn, d)
    raise ValueError("Unsupported ledger command.")


def command(conn, request, actor):
    """Single SQLite writer lock spans validation, mutations and retry receipt."""
    text(actor, "Verified owner", required=True, limit=200)
    if not isinstance(request, dict) or not isinstance(request.get("data"), dict):
        raise ValueError("A command and object payload are required.")
    key = text(request.get("idempotencyKey"), "Idempotency key", required=True, limit=120)
    if len(key) < 8:
        raise ValueError("Use an idempotency key of at least eight characters.")
    digest = hashlib.sha256(encode({"request": request, "actor": actor}).encode()).hexdigest()
    try:
        conn.execute("BEGIN IMMEDIATE")
        receipt = conn.execute("SELECT request_hash,payload FROM ledger_receipts WHERE key=?", (key,)).fetchone()
        if receipt:
            if receipt[0] != digest:
                raise ValueError("Idempotency key was already used for different contents.")
            conn.commit()
            return json.loads(receipt[1])
        result = apply_command(conn, request.get("action"), request["data"], actor)
        conn.execute("INSERT INTO ledger_receipts(key,request_hash,payload) VALUES (?,?,?)",
                     (key, digest, encode(result)))
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise
