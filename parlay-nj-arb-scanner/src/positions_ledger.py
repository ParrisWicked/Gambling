"""Owner-operated positions ledger. No provider calls or account synchronization."""

import csv
import hashlib
import io
import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .arb_alert_bot import runtime_path
from .store import connect_store, validate_store


def _now():
    return datetime.now(timezone.utc).isoformat()


def _text(value, label, max_len=300):
    value = str(value or "").strip()
    if not value or len(value) > max_len:
        raise ValueError(f"{label} is required and must be at most {max_len} characters.")
    return value


def _cents(value, label, *, positive=False):
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be a whole number of cents.")
    if value < (1 if positive else 0) or value > 100_000_000_00:
        raise ValueError(f"{label} is outside the supported range.")
    return value


def _iso(value, label="date"):
    value = _text(value, label, 80)
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} must be an ISO date or datetime.") from exc
    if dt.tzinfo is None:
        raise ValueError(f"{label} must include a timezone.")
    return dt.isoformat()


def _account(conn, account_id):
    row = conn.execute("SELECT * FROM ledger_accounts WHERE id=?", (account_id,)).fetchone()
    if not row:
        raise ValueError("Account not found.")
    return row


def _insert_entry(conn, account_id, kind, amount, *, position_id=None, occurred_at=None,
                  note="", category="unknown", evidence_ref=None, idempotency_key=None,
                  reversal_of=None, category_reviewed=False):
    existing = conn.execute("SELECT id FROM ledger_entries WHERE idempotency_key=?",
                            (idempotency_key,)).fetchone()
    if existing:
        return existing[0]
    entry_id = str(uuid.uuid4())
    conn.execute("""INSERT INTO ledger_entries
        (id,account_id,kind,amount_cents,position_id,occurred_at,note,category,category_reviewed,
         evidence_ref,reversal_of,idempotency_key,created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (entry_id, account_id, kind, amount, position_id, occurred_at or _now(), note[:500],
         category[:80], int(category_reviewed), evidence_ref, reversal_of,
         idempotency_key or str(uuid.uuid4()), _now()))
    return entry_id


def snapshot(conn):
    accounts = []
    for row in conn.execute("SELECT * FROM ledger_accounts ORDER BY name"):
        balance = row["opening_balance_cents"] + conn.execute(
            "SELECT COALESCE(SUM(amount_cents),0) FROM ledger_entries WHERE account_id=?", (row["id"],)
        ).fetchone()[0]
        open_positions = conn.execute("""SELECT COALESCE(SUM(stake_cents+fee_cents),0),COUNT(*)
            FROM ledger_positions WHERE account_id=? AND status='open'""", (row["id"],)).fetchone()
        committed = open_positions[0]
        accounts.append({
            "id": row["id"], "name": row["name"], "platform": row["platform"],
            "openingBalanceCents": row["opening_balance_cents"], "cashBalanceCents": balance,
            "availableCashCents": balance, "committedCents": committed,
            "totalRecordedFundsCents": balance + committed,
            "cashVerified": bool(row["cash_verified"]), "exposureLimitCents": row["exposure_limit_cents"],
            "timezone": row["timezone"], "openPositions": open_positions[1],
        })
    positions = [dict(row) for row in conn.execute("""SELECT p.*, a.name AS account_name,
        a.platform AS account_platform FROM ledger_positions p
        JOIN ledger_accounts a ON a.id=p.account_id ORDER BY p.placed_at DESC,p.created_at DESC""")]
    for position in positions:
        position["tax_reviewed"] = bool(position["tax_reviewed"])
    entries = [dict(row) for row in conn.execute("""SELECT e.*,a.name AS account_name,a.platform AS account_platform
        FROM ledger_entries e JOIN ledger_accounts a ON a.id=e.account_id
        ORDER BY e.occurred_at DESC,e.created_at DESC LIMIT 500""")]
    for entry in entries:
        entry["category_reviewed"] = bool(entry["category_reviewed"])
    warnings = []
    for account in accounts:
        if not account["cashVerified"]:
            warnings.append(f"{account['name']}: opening cash was not marked as checked against a statement.")
        if account["exposureLimitCents"] is not None and account["committedCents"] > account["exposureLimitCents"]:
            warnings.append(f"{account['name']}: current committed exposure exceeds its configured limit.")
    return {"accounts": accounts, "positions": positions, "entries": entries,
            "warnings": warnings, "generatedAt": _now(),
            "notice": "Manual records only; no sportsbook or exchange account is connected."}


def create_account(conn, data):
    name = _text(data.get("name"), "Account name", 100)
    platform = data.get("platform")
    if platform not in ("sportsbook", "exchange", "cash"):
        raise ValueError("Choose sportsbook, exchange or cash as the account type.")
    opening = _cents(data.get("openingBalanceCents"), "Opening balance")
    limit = data.get("exposureLimitCents")
    if limit is not None:
        limit = _cents(limit, "Exposure limit")
    timezone_name = _text(data.get("timezone", "UTC"), "Timezone", 80)
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError("Choose a valid IANA timezone, such as America/New_York.") from exc
    opened = _iso(data.get("openingAt"), "opening date")
    key = _text(data.get("idempotencyKey"), "Idempotency key", 120)
    existing = conn.execute("SELECT id FROM ledger_accounts WHERE idempotency_key=?", (key,)).fetchone()
    if existing:
        return existing[0]
    if conn.execute("SELECT 1 FROM ledger_accounts WHERE platform=? AND name=?", (platform,name)).fetchone():
        raise ValueError("An account with this name and type already exists.")
    account_id, now = str(uuid.uuid4()), _now()
    conn.execute("""INSERT INTO ledger_accounts
        (id,name,platform,opening_balance_cents,opening_at,cash_verified,exposure_limit_cents,
         timezone,idempotency_key,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (account_id,name,platform,opening,opened,int(data.get("cashVerified") is True),
         limit,timezone_name,key,now,now))
    return account_id


def create_position(conn, data):
    account_id = _text(data.get("accountId"), "Account")
    account = _account(conn, account_id)
    kind = data.get("kind")
    if kind not in ("sportsbook_bet", "kalshi_fill"):
        raise ValueError("Actual position type must be a sportsbook bet or Kalshi fill.")
    if (kind == "sportsbook_bet" and account["platform"] != "sportsbook") or (
        kind == "kalshi_fill" and account["platform"] != "exchange"
    ):
        raise ValueError("Choose an account matching the position type: sportsbook bet or exchange fill.")
    stake = _cents(data.get("stakeCents"), "Stake", positive=True)
    fee = _cents(data.get("feeCents", 0), "Fee")
    key = _text(data.get("idempotencyKey"), "Idempotency key", 120)
    placed = _iso(data.get("placedAt"), "placed date")
    category = str(data.get("taxCategory") or "unknown")[:80]
    group_id = str(data.get("groupId") or "").strip() or None
    event, market = str(data.get("event") or "")[:300], str(data.get("market") or "")[:200]
    selection = str(data.get("selection") or "")[:200]
    external = str(data.get("externalRef") or "")[:200] or None
    evidence = str(data.get("evidenceRef") or "")[:500] or None
    reviewed = int(data.get("taxReviewed") is True)
    existing = conn.execute("""SELECT id,account_id,group_id,kind,event,market,selection,external_ref,
        placed_at,stake_cents,fee_cents,tax_category,tax_reviewed,evidence_ref
        FROM ledger_positions WHERE idempotency_key=?""", (key,)).fetchone()
    if existing:
        expected = (account_id,group_id,kind,event,market,selection,external,placed,stake,fee,
                    category,reviewed,evidence)
        actual = tuple(existing[index] for index in range(1,14))
        if actual != expected:
            raise ValueError("Idempotency key was already used for a different position.")
        return existing["id"] if isinstance(existing, sqlite3.Row) else existing[0]
    pos_id, now = str(uuid.uuid4()), _now()
    conn.execute("""INSERT INTO ledger_positions
        (id,account_id,group_id,kind,status,event,market,selection,external_ref,placed_at,
         stake_cents,fee_cents,tax_category,tax_reviewed,evidence_ref,idempotency_key,created_at,updated_at)
        VALUES (?,?,?,?,'draft',?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (pos_id,account_id,group_id,kind,event,market,selection,external,placed,stake,fee,category,
         reviewed,evidence,key,now,now))
    return pos_id


def post_position(conn, position_id, data):
    row = conn.execute("SELECT * FROM ledger_positions WHERE id=?", (position_id,)).fetchone()
    if not row:
        raise ValueError("Position not found.")
    if row["status"] == "open":
        return row["id"]
    if row["status"] != "draft":
        raise ValueError("Only a draft can be posted.")
    account = _account(conn, row["account_id"])
    balance = account["opening_balance_cents"] + conn.execute(
        "SELECT COALESCE(SUM(amount_cents),0) FROM ledger_entries WHERE account_id=?",
        (row["account_id"],)).fetchone()[0]
    if balance < row["stake_cents"] + row["fee_cents"]:
        raise ValueError("Recorded available cash is insufficient for the stake and fee.")
    limit = account["exposure_limit_cents"]
    committed = conn.execute("""SELECT COALESCE(SUM(stake_cents+fee_cents),0)
        FROM ledger_positions WHERE account_id=? AND status='open'""", (row["account_id"],)).fetchone()[0]
    if limit is not None and committed + row["stake_cents"] + row["fee_cents"] > limit:
        raise ValueError("Configured exposure limit would be exceeded.")
    conn.execute("UPDATE ledger_positions SET status='open',updated_at=? WHERE id=?", (_now(), position_id))
    _insert_entry(conn,row["account_id"],"position_stake",-row["stake_cents"],
                  position_id=position_id,occurred_at=row["placed_at"],
                  note="Actual position posted",category=row["tax_category"],
                  evidence_ref=row["evidence_ref"],idempotency_key=f"position:{position_id}:stake",
                  category_reviewed=row["tax_reviewed"])
    if row["fee_cents"]:
        _insert_entry(conn,row["account_id"],"position_fee",-row["fee_cents"],
                      position_id=position_id,occurred_at=row["placed_at"],
                      note="Position fee",category=row["tax_category"],
                      evidence_ref=row["evidence_ref"],idempotency_key=f"position:{position_id}:fee",
                      category_reviewed=row["tax_reviewed"])
    return position_id


def edit_draft(conn, position_id, data):
    row = conn.execute("SELECT * FROM ledger_positions WHERE id=?", (position_id,)).fetchone()
    if not row or row["status"] != "draft":
        raise ValueError("Only an existing draft position can be edited.")
    stake = _cents(data.get("stakeCents", row["stake_cents"]), "Stake", positive=True)
    fee = _cents(data.get("feeCents", row["fee_cents"]), "Fee")
    placed = _iso(data.get("placedAt", row["placed_at"]), "placed date")
    conn.execute("""UPDATE ledger_positions SET event=?,market=?,selection=?,stake_cents=?,
        fee_cents=?,placed_at=?,tax_category=?,tax_reviewed=?,group_id=?,external_ref=?,evidence_ref=?,
        updated_at=? WHERE id=? AND status='draft'""",
        (str(data.get("event",row["event"]))[:300],str(data.get("market",row["market"]))[:200],
         str(data.get("selection",row["selection"]))[:200],stake,fee,placed,
         str(data.get("taxCategory",row["tax_category"]))[:80],
         int(data.get("taxReviewed") is True),str(data.get("groupId",row["group_id"]) or "")[:120] or None,
         str(data.get("externalRef",row["external_ref"]) or "")[:200] or None,
         str(data.get("evidenceRef",row["evidence_ref"]) or "")[:500] or None,_now(),position_id))
    return position_id


def settle_position(conn, position_id, data):
    row = conn.execute("SELECT * FROM ledger_positions WHERE id=?", (position_id,)).fetchone()
    if (row and row["status"] in ("settled", "void") and row["outcome"] == data.get("outcome")
            and row["payout_cents"] == data.get("payoutCents")):
        return row["id"]
    if not row or row["status"] != "open":
        raise ValueError("Only an open position can be settled.")
    outcome = data.get("outcome")
    if outcome not in ("win", "loss", "push", "void", "partial"):
        raise ValueError("Choose win, loss, push, void or partial.")
    payout = _cents(data.get("payoutCents"), "Gross payout")
    if outcome == "loss" and payout != 0:
        raise ValueError("A loss must have zero payout. Use partial if there was a return.")
    if outcome == "push" and payout != row["stake_cents"]:
        raise ValueError("A push must return exactly the stake.")
    if outcome == "void" and payout != row["stake_cents"]:
        raise ValueError("A void must return exactly the stake; record refunded fees separately.")
    if outcome == "win" and payout <= row["stake_cents"]:
        raise ValueError("A win payout must exceed the stake; use partial for other returns.")
    settled_at = _iso(data.get("settledAt"), "settlement date")
    reviewed = int(data.get("taxReviewed") is True) if "taxReviewed" in data else row["tax_reviewed"]
    conn.execute("""UPDATE ledger_positions SET status=?,outcome=?,payout_cents=?,tax_category=?,
        tax_reviewed=?,updated_at=? WHERE id=?""",
        ("void" if outcome == "void" else "settled",outcome,payout,
         str(data.get("taxCategory") or row["tax_category"])[:80],reviewed,_now(),position_id))
    _insert_entry(conn,row["account_id"],"settlement_payout",payout,position_id=position_id,
                  occurred_at=settled_at,note=f"Settlement: {outcome}",
                  category=str(data.get("taxCategory") or row["tax_category"]),
                  evidence_ref=str(data.get("evidenceRef") or row["evidence_ref"] or ""),
                  idempotency_key=f"position:{position_id}:settlement",
                  category_reviewed=bool(reviewed))
    return position_id


def record_cash_entry(conn, data):
    account_id = _text(data.get("accountId"), "Account")
    _account(conn, account_id)
    kind = data.get("kind")
    if kind not in ("deposit", "withdrawal", "fee", "adjustment"):
        raise ValueError("Choose deposit, withdrawal, fee or adjustment.")
    amount = _cents(data.get("amountCents"), "Amount", positive=True)
    if kind in ("withdrawal", "fee") or (kind == "adjustment" and data.get("direction") == "decrease"):
        amount = -amount
    if kind == "adjustment" and data.get("direction") not in ("increase", "decrease"):
        raise ValueError("Choose whether the adjustment increases or decreases recorded cash.")
    occurred = _iso(data.get("occurredAt"), "transaction date")
    key = _text(data.get("idempotencyKey"), "Idempotency key", 120)
    note = str(data.get("note") or "")[:500]
    category = str(data.get("taxCategory") or "unknown")[:80]
    evidence = str(data.get("evidenceRef") or "")[:500] or None
    reviewed = data.get("taxReviewed") is True
    previous = conn.execute("""SELECT id,account_id,kind,amount_cents,occurred_at,note,category,
        category_reviewed,evidence_ref FROM ledger_entries WHERE idempotency_key=?""", (key,)).fetchone()
    if previous:
        expected = (account_id,kind,amount,occurred,note,category,int(reviewed),evidence)
        actual = tuple(previous[index] for index in range(1,9))
        if actual != expected:
            raise ValueError("Idempotency key was already used for a different cash entry.")
        return previous["id"] if isinstance(previous, sqlite3.Row) else previous[0]
    current = snapshot(conn)
    account = next(a for a in current["accounts"] if a["id"] == account_id)
    if amount < 0 and account["availableCashCents"] < -amount:
        raise ValueError("Recorded available cash is insufficient.")
    entry = _insert_entry(conn,account_id,kind,amount,occurred_at=occurred,
                          note=note,category=category,evidence_ref=evidence,
                          idempotency_key=key,category_reviewed=reviewed)
    return entry


def reverse_entry(conn, entry_id, data):
    row = conn.execute("SELECT * FROM ledger_entries WHERE id=?", (entry_id,)).fetchone()
    if not row:
        raise ValueError("Ledger entry not found.")
    if row["kind"] == "reversal":
        raise ValueError("A reversal cannot itself be reversed. Add a documented adjustment instead.")
    previous = conn.execute("SELECT id FROM ledger_entries WHERE reversal_of=?", (entry_id,)).fetchone()
    if previous:
        return previous[0]
    when = _iso(data.get("occurredAt"), "correction date")
    note = _text(data.get("note"), "Correction note", 500)
    if row["position_id"]:
        originals = conn.execute("SELECT * FROM ledger_entries WHERE position_id=? AND kind!='reversal'",
                                 (row["position_id"],)).fetchall()
    else:
        originals = [row]
    pending = [original for original in originals if not conn.execute(
        "SELECT 1 FROM ledger_entries WHERE reversal_of=?", (original["id"],)).fetchone()]
    account = _account(conn, row["account_id"])
    current = account["opening_balance_cents"] + conn.execute(
        "SELECT COALESCE(SUM(amount_cents),0) FROM ledger_entries WHERE account_id=?",
        (row["account_id"],)).fetchone()[0]
    impact = -sum(original["amount_cents"] for original in pending)
    if current + impact < 0:
        raise ValueError("Reversal would make recorded cash negative; add a documented adjustment instead.")
    target_id = None
    for original in pending:
        entry = _insert_entry(conn,original["account_id"],"reversal",-original["amount_cents"],
                              position_id=original["position_id"],occurred_at=when,
                              note=note,category=original["category"],
                              evidence_ref=data.get("evidenceRef"),
                              idempotency_key=f"reversal:{original['id']}",
                              reversal_of=original["id"],
                              category_reviewed=original["category_reviewed"])
        if original["id"] == entry_id:
            target_id = entry
    if row["position_id"]:
        conn.execute("UPDATE ledger_positions SET status='reversed',updated_at=? WHERE id=?",
                     (_now(),row["position_id"]))
    if target_id:
        return target_id
    previous = conn.execute("SELECT id FROM ledger_entries WHERE reversal_of=?", (entry_id,)).fetchone()
    return previous[0] if previous else entry


def _parse_import(csv_text):
    if not isinstance(csv_text, str) or len(csv_text.encode("utf-8")) > 1_000_000:
        raise ValueError("CSV upload must be text no larger than 1 MB.")
    reader = csv.DictReader(io.StringIO(csv_text))
    required = {"account_id","kind","placed_at","stake_cents"}
    if not reader.fieldnames or not required <= set(reader.fieldnames):
        raise ValueError("CSV needs headers: account_id, kind, placed_at, stake_cents. Optional: event, market, selection, fee_cents, external_ref, tax_category, evidence_ref.")
    rows, errors = [], []
    for number, raw in enumerate(reader, start=2):
        try:
            row = {key: (value or "").strip() for key, value in raw.items() if key}
            row["accountId"] = row.pop("account_id")
            row["kind"] = row["kind"]
            row["placedAt"] = row.pop("placed_at")
            row["stakeCents"] = int(row.pop("stake_cents"))
            row["feeCents"] = int(row.pop("fee_cents", "") or 0)
            stable = row.get("external_ref") or hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest()
            row["idempotencyKey"] = "csv:" + hashlib.sha256(
                f"{row['accountId']}:{stable}".encode()).hexdigest()
            row["externalRef"] = row.get("external_ref")
            row["taxCategory"] = row.get("tax_category") or "unknown"
            row["taxReviewed"] = (row.get("tax_reviewed") or "").lower() in ("true","yes","1")
            row["evidenceRef"] = row.get("evidence_ref")
            row["event"] = row.get("event")
            row["market"] = row.get("market")
            row["selection"] = row.get("selection")
            _account_dummy = row["accountId"]
            if row["kind"] not in ("sportsbook_bet","kalshi_fill"):
                raise ValueError("kind must be sportsbook_bet or kalshi_fill")
            _cents(row["stakeCents"], "stake_cents", positive=True)
            _cents(row["feeCents"], "fee_cents")
            _iso(row["placedAt"], "placed_at")
            rows.append(row)
        except (ValueError, TypeError) as exc:
            errors.append({"line": number, "message": str(exc)})
    return rows, errors


def import_preview(conn, data):
    rows, errors = _parse_import(data.get("csv"))
    for index, row in enumerate(rows):
        if not conn.execute("SELECT 1 FROM ledger_accounts WHERE id=?", (row["accountId"],)).fetchone():
            errors.append({"line": index + 2, "message": "Account ID does not exist."})
    duplicate_count = sum(1 for row in rows if conn.execute(
        "SELECT 1 FROM ledger_positions WHERE idempotency_key=?", (row["idempotencyKey"],)).fetchone())
    return {"rows": rows, "errors": errors, "validRows": len(rows)-len(errors),
            "duplicates": duplicate_count, "canConfirm": bool(rows) and not errors}


def import_confirm(conn, data):
    preview = import_preview(conn, data)
    if not preview["canConfirm"]:
        raise ValueError("Import has validation errors or no valid rows; nothing was imported.")
    created = []
    for row in preview["rows"]:
        created.append(create_position(conn, row))
    return {"created": len(created), "positionIds": created, "duplicates": preview["duplicates"],
            "message": "Imported as drafts. Review and post each actual position before it affects cash."}


def export_csv(conn, year, timezone_name):
    if not isinstance(year, int) or year < 2000 or year > 2100:
        raise ValueError("Select a year from 2000 through 2100.")
    try:
        tz = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise ValueError("Choose a valid IANA timezone.") from exc
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(["date", "record_type", "account", "platform", "position_type", "event",
        "market", "selection", "outcome", "tax_category", "tax_category_reviewed", "stake_cents", "fee_cents",
        "gross_payout_cents", "proceeds_cents", "cost_basis_cents", "gross_winnings_cents",
        "gross_losses_cents", "cash_flow_cents", "hedge_group_id", "external_reference", "evidence_reference",
        "assumptions"])
    for p in conn.execute("""SELECT p.*,a.name AS account_name,a.platform AS account_platform
        FROM ledger_positions p JOIN ledger_accounts a ON a.id=p.account_id
        ORDER BY p.placed_at,p.id"""):
        dt = datetime.fromisoformat(p["placed_at"].replace("Z","+00:00")).astimezone(tz)
        if dt.year != year:
            continue
        payout = p["payout_cents"] or 0
        gross = payout-p["stake_cents"] if p["payout_cents"] is not None else None
        writer.writerow([dt.isoformat(), "position",p["account_name"],p["account_platform"],p["kind"],
            p["event"],p["market"],p["selection"],p["outcome"] or p["status"],p["tax_category"],bool(p["tax_reviewed"]),
            p["stake_cents"],p["fee_cents"],p["payout_cents"] if p["payout_cents"] is not None else "",
            p["payout_cents"] if p["payout_cents"] is not None else "",p["stake_cents"],
            max(gross, 0) if gross is not None else "",max(-gross, 0) if gross is not None else "",
            "",p["group_id"] or "",p["external_ref"] or "",p["evidence_ref"] or "",
            "Gross winnings/losses are payout minus stake before fees. Returned principal is included in proceeds. Tax category is user-entered; unknown remains unknown."])
    for e in conn.execute("""SELECT e.*,a.name AS account_name,a.platform AS account_platform
        FROM ledger_entries e JOIN ledger_accounts a ON a.id=e.account_id
        ORDER BY e.occurred_at,e.id"""):
        dt = datetime.fromisoformat(e["occurred_at"].replace("Z","+00:00")).astimezone(tz)
        if dt.year != year:
            continue
        writer.writerow([dt.isoformat(),e["kind"],e["account_name"],e["account_platform"],"",
            "","","","",e["category"],bool(e["category_reviewed"]),"","","","","","",e["amount_cents"],"","",e["evidence_ref"] or "",
            "Cash flow only; not a tax determination."])
    # Spreadsheet applications must not interpret user-provided labels as formulas.
    output = io.StringIO(newline="")
    safe_writer = csv.writer(output)
    for row in csv.reader(io.StringIO(out.getvalue())):
        safe_writer.writerow([("'" + value) if isinstance(value, str) and value.lstrip(" \t\r\n").startswith(("=", "+", "-", "@")) else value
                              for value in row])
    return output.getvalue()


def run(action, data):
    conn = connect_store(runtime_path("ARB_DB_PATH", "arb_scanner.db"), create=False)
    try:
        # Ledger HTTP operations never migrate or create financial stores.
        # Upgrade explicitly with the offline recovery/migration command.
        validate_store(conn)
        conn.row_factory = sqlite3.Row
        if action not in ("snapshot", "export", "import-preview"):
            conn.execute("BEGIN IMMEDIATE")
        if action == "snapshot":
            result = snapshot(conn)
        elif action == "account":
            result = {"id": create_account(conn, data)}
        elif action == "position":
            result = {"id": create_position(conn, data)}
        elif action == "edit-draft":
            result = {"id": edit_draft(conn, data["positionId"], data)}
        elif action == "post":
            result = {"id": post_position(conn, data["positionId"], data)}
        elif action == "settle":
            result = {"id": settle_position(conn, data["positionId"], data)}
        elif action == "cash-entry":
            result = {"id": record_cash_entry(conn, data)}
        elif action == "reverse":
            result = {"id": reverse_entry(conn, data["entryId"], data)}
        elif action == "import-preview":
            result = import_preview(conn, data)
        elif action == "import-confirm":
            result = import_confirm(conn, data)
        elif action == "export":
            result = {"csv": export_csv(conn, data.get("year"), data.get("timezone", "UTC"))}
        else:
            raise ValueError("Unknown ledger action.")
        conn.commit()
        return result
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        body = json.load(sys.stdin)
        print(json.dumps(run(sys.argv[1], body), allow_nan=False))
    except (ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(2)
