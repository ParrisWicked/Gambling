"""Bounded, frozen CSV previews and deterministic tax-preparation projections."""

import csv
import io
import json
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .ledger import (
    MONEY_FIELDS, NOTES, encode, get_snapshot, normalize_entry, now, objects,
    post_entry, text, uid,
)

CSV_FIELDS = {
    "accountId", "kind", "occurredAt", "externalRef", "amountCents", "feeCents",
    "label", "groupId", "contracts", "positionId", "basisCents", "proceedsCents",
    "outcome", "evidence", "note", "category", "categoryReviewed",
}
INTEGER_FIELDS = {"amountCents", "feeCents", "contracts", "basisCents", "proceedsCents"}


def parse_csv(raw):
    raw = text(raw, "CSV", required=True, limit=60000)
    if len(raw.encode("utf-8")) > 60000:
        raise ValueError("CSV must fit within 60KB.")
    reader = csv.DictReader(io.StringIO(raw.lstrip("\ufeff")), strict=True)
    headers = reader.fieldnames or []
    if (not {"accountId", "kind", "occurredAt", "externalRef"} <= set(headers)
            or set(headers) - CSV_FIELDS or len(set(headers)) != len(headers)):
        raise ValueError("CSV headers must be unique supported fields, including accountId,kind,occurredAt,externalRef.")
    rows = []
    try:
        for n, row in enumerate(reader, 2):
            if len(rows) >= 200 or None in row or any(v is None for v in row.values()):
                raise ValueError("CSV must have at most 200 rows, with exactly one value per header.")
            try:
                for field in INTEGER_FIELDS & row.keys():
                    value = row[field].strip()
                    if not value:
                        row[field] = 0
                    elif value.lstrip("-").isascii() and value.lstrip("-").isdigit():
                        row[field] = int(value)
                    else:
                        raise ValueError(f"{field} must use integer cents/counts, not formatted currency.")
                if "categoryReviewed" in row:
                    value = row["categoryReviewed"].strip().lower()
                    if value not in {"", "false", "true"}:
                        raise ValueError("categoryReviewed must be true or false.")
                    row["categoryReviewed"] = value == "true"
                normalized = normalize_entry(row)
                if not normalized["externalRef"]:
                    raise ValueError("Every imported row requires a statement externalRef.")
                rows.append(normalized)
            except ValueError as exc:
                raise ValueError(f"CSV row {n}: {exc}") from None
    except csv.Error:
        raise ValueError("Malformed CSV; check quoting and columns.") from None
    if not rows:
        raise ValueError("CSV contains no transaction rows.")
    return rows


def import_command(conn, action, d, actor):
    if action == "import_preview":
        rows = parse_csv(d.get("csv"))
        results = []
        conn.execute("SAVEPOINT import_simulation")
        try:
            for i, row in enumerate(rows, 2):
                try:
                    results.append(post_entry(conn, row, actor))
                except ValueError as exc:
                    raise ValueError(f"CSV row {i}: {exc}") from None
        finally:
            conn.execute("ROLLBACK TO import_simulation")
            conn.execute("RELEASE import_simulation")
        preview = {"rows": rows, "duplicates": sum(r["duplicate"] for r in results),
                   "warnings": sorted({w for r in results for w in r["warnings"]}),
                   "actor": actor, "recordedAt": now()}
        preview_id = uid()
        conn.execute("INSERT INTO ledger_imports(id,payload) VALUES (?,?)", (preview_id, encode(preview)))
        return {"id": preview_id, **preview}
    preview_id = d.get("id")
    previous = conn.execute("SELECT payload FROM ledger_import_posts WHERE id=?", (preview_id,)).fetchone()
    if previous:
        return json.loads(previous[0])
    saved = conn.execute("SELECT payload FROM ledger_imports WHERE id=?", (preview_id,)).fetchone()
    if not saved:
        raise ValueError("Preview not found. Preview the CSV before confirming.")
    preview = json.loads(saved[0])
    results = [post_entry(conn, row, actor) for row in preview["rows"]]
    result = {"id": preview_id, "posted": sum(not r["duplicate"] for r in results),
              "duplicates": sum(r["duplicate"] for r in results),
              "entryIds": [r["id"] for r in results],
              "warnings": sorted({w for r in results for w in r["warnings"]})}
    conn.execute("INSERT INTO ledger_import_posts(id,payload) VALUES (?,?)", (preview_id, encode(result)))
    return result


def report(conn, year, timezone_name):
    if type(year) is not int or not 2000 <= year <= 2200:
        raise ValueError("Choose a tax year from 2000 to 2200.")
    try:
        tz = ZoneInfo(text(timezone_name, "Timezone", required=True, limit=100))
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("Choose a valid IANA timezone, such as America/New_York.") from None
    snapshot = get_snapshot(conn)
    accounts = {a["id"]: a for a in snapshot["accounts"]}
    exported = now()
    notes = (NOTES + " Grouping: occurrence date in selected timezone, platform and latest owner-reviewed category. "
             "No cross-platform netting. Fees expensed on occurrence date; released basis only for settlements. "
             "Signed reversals use their own occurrence year; cross-year corrections need adviser review. "
             "Latest category reviews as of export generation; open basis is not a realized loss.")
    rows, totals, included = [], {}, set()
    # Effective dates define report order, not the timestamp an old record was
    # entered. Corrections remain visible on their own selected reporting date.
    for e in sorted(snapshot["entries"], key=lambda row: (row["occurredAt"], row["recordedAt"], row["id"])):
        local = datetime.fromisoformat(e["occurredAt"]).astimezone(tz)
        if local.year != year:
            continue
        included.add(e["id"])
        a = accounts[e["accountId"]]
        category = e["category"] if e["categoryReviewed"] else "unknown"
        row = {
            "recordType": "transaction", "year": str(year), "timezone": timezone_name,
            "exportedAt": exported, "platform": a["platform"], "account": a["name"],
            "accountId": a["id"], "entryId": e["id"], "kind": e["kind"],
            "occurredAtUTC": e["occurredAt"], "occurredAtLocal": local.isoformat(),
            "recordedAt": e["recordedAt"], "actor": e["actor"], "positionId": e["positionId"],
            "groupId": e["groupId"], "label": e["label"], "outcome": e["outcome"],
            "externalRef": e["externalRef"], "category": category,
            "categoryReviewed": str(e["categoryReviewed"]).lower(),
            "evidence": e["evidence"], "note": e["note"], "reversalOf": e["reversalOf"],
            "reversed": str(e["reversed"]).lower(), "contracts": str(e["contracts"]),
            "assumptions": notes,
        }
        key = (a["platform"], category)
        total = totals.setdefault(key, dict.fromkeys(MONEY_FIELDS, 0))
        for field in MONEY_FIELDS:
            # Decimal string conversion, never binary-float arithmetic.
            row[field] = str(e[field])
            row[field.removesuffix("Cents") + "USD"] = format(Decimal(e[field]) / 100, ".2f")
            total[field] += e[field]
        rows.append(row)
    summaries = []
    for (platform, category), values in sorted(totals.items()):
        summary = {"recordType": "summary", "year": str(year), "timezone": timezone_name,
                   "exportedAt": exported, "platform": platform, "category": category,
                   "assumptions": notes}
        for field, value in values.items():
            summary[field] = str(value)
            summary[field.removesuffix("Cents") + "USD"] = format(Decimal(value) / 100, ".2f")
        summaries.append(summary)
    columns = ["recordType", "year", "timezone", "exportedAt", "platform", "account", "accountId",
               "entryId", "kind", "occurredAtUTC", "occurredAtLocal", "recordedAt", "actor",
               "positionId", "groupId", "label", "outcome", "externalRef", "category", "categoryReviewed",
               "evidence", "note", "reversalOf", "reversed", "contracts"]
    for field in MONEY_FIELDS:
        columns += [field, field.removesuffix("Cents") + "USD"]
    columns += ["assumptions"]
    audits = {
        "Category_Reviews": [r for r in objects(conn, "ledger_reviews") if r["entryId"] in included],
        "Account_History": [r for r in objects(conn, "ledger_account_changes") if r["accountId"] in accounts],
        "Recorded_Accounts": snapshot["accounts"],
    }
    return {"year": year, "timezone": timezone_name, "notes": notes, "columns": columns,
            "rows": rows, "summaries": summaries, "audits": audits}
