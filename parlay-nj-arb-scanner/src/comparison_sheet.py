"""Read-only spreadsheet projection. No API requests, initialization or trades."""

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .arb_alert_bot import (
    _american_price, _as_utc_datetime, american_to_decimal, classify_quote_freshness,
    is_valid_number, runtime_path,
)
from .cross_platform_data import quote_status
from .sheet_columns import BOOKS, columns
from .sheet_math import audit
from .store import connect_store
from .settlement_review import project_review, COMPLETION
from .fee_spec_review import fee_spec_status
from .ladder_math import add_fee_provenance

MAX_ROWS = 10000
NOTE = ("HISTORICAL saved snapshots, not live executable prices. *Conditional Min Net means "
        "MIN of the two modeled normal-settlement outcomes only, not a guarantee. "
        "Net outcomes are conservatively floored to whole cents. "
         "Push/void stress losses are separate from the two normal outcomes, not a guarantee. "
         "Kalshi workbook rows are locked snapshots; use the app for ladder what-if changes. "
         + COMPLETION + " Blank values were not retained "
        "or are not applicable. Book quote A/B refer to the named event sides; audit legs "
        "are identified separately. Only selected legs receive a stake, not every quoted book.")


def utc(value):
    dt = _as_utc_datetime(value)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ") if dt else str(value or "")


def groups(event, now):
    """All saved quotes, including stale quotes and non-arbitrage markets."""
    home, away = event.get("home_team"), event.get("away_team")
    if not home or not away or home == away:
        return {}
    result = {}
    for book in event.get("bookmakers", []) or []:
        if not isinstance(book, dict) or book.get("key") not in BOOKS:
            continue
        for market in book.get("markets", []) or []:
            if not isinstance(market, dict) or market.get("key") not in ("h2h", "spreads"):
                continue
            outs = market.get("outcomes", [])
            if not isinstance(outs, list) or len(outs) != 2 or not all(isinstance(o, dict) for o in outs):
                continue
            if {o.get("name") for o in outs} != {home, away}:
                continue
            by_name = {o["name"]: o for o in outs}
            point = None
            if market["key"] == "spreads":
                pa, pb = by_name[home].get("point"), by_name[away].get("point")
                if not is_valid_number(pa) or not is_valid_number(pb) or abs(float(pa) + float(pb)) > 1e-6:
                    continue
                point = float(pa)
            key = "h2h" if point is None else f"spreads:{point:g}"
            entry = result.setdefault(key, {"point": point, "quotes": [], "home": home, "away": away})
            for side, team in (("a", home), ("b", away)):
                out = by_name[team]
                price = _american_price(out.get("price"))
                if price is None:
                    continue
                status = classify_quote_freshness(market, out, event, now)
                start = _as_utc_datetime(event.get("commence_time"))
                if start and start <= now:
                    status = "stale"
                entry["quotes"].append({
                    "book": book["key"], "side": side, "team": team, "price": price,
                    "point": out.get("point"), "freshness": status,
                })
    return result


def fresh(statuses):
    statuses = list(statuses)
    if "stale" in statuses:
        return "STALE"
    return "FRESH" if statuses and all(s == "fresh" for s in statuses) else "UNKNOWN"


def base_row(row_id, event_id, sport, matchup, market, captured, start, kind, status="UNKNOWN"):
    values = {col["key"]: None for col in columns()}
    values.update(matchupMarket=f"{matchup} / {market}", matchup=matchup, captured=utc(captured),
                  sport=sport, start=utc(start), market=market, freshness=status,
                  badges="HISTORICAL | REVIEW REQUIRED", settlement="Two-way rules may differ. " + NOTE)
    return {
        "id": str(row_id), "eventId": str(event_id), "sport": sport,
        "kind": kind, "freshness": status, "values": values,
    }


def add_quotes(row, group, selected=()):
    if not group:
        row["values"]["settlement"] += " Full historical book matrix unavailable."
        return
    v = row["values"]
    point = group["point"]
    for side, team in (("a", group["home"]), ("b", group["away"])):
        pt = point if side == "a" or point is None else -point
        v["side" + side.upper()] = team if pt is None else f"{team} {pt:+g}"
    if point is not None and float(point).is_integer():
        v["settlement"] = "PUSH RISK: integer-point spread; push outcomes not modeled. " + v["settlement"]
    for q in group["quotes"]:
        prefix = q["book"] + "_" + q["side"] + "_"
        dec = american_to_decimal(q["price"])
        # Duplicate offers use the better price for this book/side.
        if v.get(prefix + "decimal") is not None and v[prefix + "decimal"] > dec:
            continue
        v[prefix + "american"], v[prefix + "decimal"], v[prefix + "implied"] = q["price"], dec, 1 / dec
        v[prefix + "stake"] = next((
            stake for book, pick, stake in selected
            if book == q["book"] and (pick == q["team"] or str(pick).startswith(q["team"] + " "))
        ), None)


def read_sheet(event_id=None, db_path=None, now=None):
    now = now or datetime.now(timezone.utc)
    fee_status = fee_spec_status(now)
    notes = NOTE + ((" " + fee_status["feeSpecWarning"]) if fee_status["feeSpecWarning"] else "")
    result = {"generatedAt": now.isoformat(), "columns": columns(), "rows": [],
              "notes": notes, "alertHistory": [], "scans": []}
    path = Path(db_path or runtime_path("ARB_DB_PATH", "arb_scanner.db"))
    if not path.is_file():
        return result
    conn = connect_store(path, readonly=True)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("BEGIN")  # All tabs come from one consistent SQLite snapshot.
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        snapshots, latest = {}, {}
        if "event_snapshots" in tables:
            query = "SELECT * FROM event_snapshots"
            params = ()
            if event_id:
                query += " WHERE event_id=?"
                params = (event_id,)
            for saved in conn.execute(query + " ORDER BY id DESC LIMIT 10001", params):
                event = json.loads(saved["payload"])
                key = (saved["sport"], saved["event_id"], saved["captured_at"])
                snapshots[key] = (event, groups(event, now))
                latest.setdefault((saved["sport"], saved["event_id"]), key)
            if len(snapshots) > MAX_ROWS:
                raise ValueError("Snapshot is too large. Export one selected event instead.")

        represented = set()
        best_pairs = {}
        known_fps = set()
        obs_filter = (" WHERE COALESCE(NULLIF(json_extract(payload,'$.event_id'),''),"
                      "'legacy:' || fingerprint)=?") if event_id else ""
        params = (event_id,) if event_id else ()
        for saved in conn.execute("SELECT * FROM observations" + obs_filter +
                                  " ORDER BY observed_at DESC LIMIT 10001", params):
            arb = json.loads(saved["payload"])
            eid = arb.get("event_id") or "legacy:" + saved["fingerprint"]
            if event_id and eid != event_id:
                continue
            known_fps.add(saved["fingerprint"])
            key = (saved["sport"], eid, arb.get("source_captured_at"))
            source = snapshots.get(key)
            mk = "h2h"
            if arb.get("point_a") is not None:
                home = source[0].get("home_team", "") if source else ""
                home_pt = arb.get("point_a") if str(arb["side_a"]).startswith(home + " ") else arb.get("point_b")
                mk = f"spreads:{float(home_pt):g}" if home_pt is not None else "missing"
            represented.add((key, mk))
            group = source[1].get(mk) if source else None
            deadline = _as_utc_datetime(arb.get("fresh_until"))
            start = _as_utc_datetime(saved["start_time"])
            status = ("STALE" if start and start <= now else
                      "FRESH" if arb["freshness"] == "fresh" and deadline and deadline > now else
                      "STALE" if arb["freshness"] == "fresh" else "UNKNOWN")
            row = base_row("arb:" + str(saved["id"]), eid, saved["sport"], saved["matchup"],
                           saved["market_label"], saved["observed_at"], saved["start_time"], "book_arb", status)
            v = row["values"]
            selected = [(arb[f"book_{s}"], arb[f"side_{s}"], arb[f"stake_{s}"]) for s in ("a", "b")]
            add_quotes(row, group, selected)
            for side in ("a", "b"):
                v.update({f"leg_{side}_book": arb[f"book_{side}"], f"leg_{side}_pick": arb[f"side_{side}"],
                          f"leg_{side}_decimal": american_to_decimal(arb[f"price_{side}"]),
                          f"leg_{side}_stake": arb[f"stake_{side}"]})
            v.update(contractCost=0, fee=0, contracts=0, bestPair=f"{arb['book_a']} {arb['side_a']} / {arb['book_b']} {arb['side_b']}")
            best_pairs[(key, mk)] = v["bestPair"]
            if not group:
                # Historical rows can still expose the actually retained legs.
                for side in ("a", "b"):
                    book = arb[f"book_{side}"]
                    if book in BOOKS:
                        dec = american_to_decimal(arb[f"price_{side}"])
                        for field, val in (("american", arb[f"price_{side}"]), ("decimal", dec),
                                           ("implied", 1 / dec), ("stake", arb[f"stake_{side}"])):
                            v[f"{book}_{side}_{field}"] = val
                        v["side" + side.upper()] = arb[f"side_{side}"]
                if any(arb.get("point_" + s) is not None and float(arb["point_" + s]).is_integer() for s in ("a", "b")):
                    v["settlement"] = "PUSH RISK: integer spread. " + v["settlement"]
            audit(v, "book_arb")
            result["rows"].append(row)

        # Include every scanned market, even when no opportunity was detected.
        for key in latest.values():
            event, markets = snapshots[key]
            for mk, group in markets.items():
                if (key, mk) in represented:
                    continue
                market = "Moneyline (H2H)" if mk == "h2h" else f"Spread (home {group['point']:+g})"
                row = base_row("market:" + "|".join(key) + ":" + mk, key[1], key[0],
                               f"{event.get('away_team')} @ {event.get('home_team')}", market,
                               key[2], event.get("commence_time"), "market",
                               fresh(q["freshness"] for q in group["quotes"]))
                add_quotes(row, group)
                row["values"]["settlement"] += " No qualifying cash arb saved; P&L is not applicable."
                result["rows"].append(row)

        if "hedge_comparisons" in tables:
            hedge_filter = " WHERE json_extract(payload,'$.eventId')=?" if event_id else ""
            for saved in conn.execute("SELECT * FROM hedge_comparisons" + hedge_filter +
                                      " ORDER BY observed_at DESC LIMIT 10001", params):
                comp = json.loads(saved["payload"])
                if event_id and comp["eventId"] != event_id:
                    continue
                status = quote_status(comp, now)
                row = base_row("kalshi:" + str(saved["id"]), comp["eventId"], comp["sport"],
                               comp["matchup"], "Moneyline / Kalshi game winner",
                               comp["observedAt"], comp["startTime"], "kalshi",
                               "STALE" if status == "stale" else "UNKNOWN")
                source = snapshots.get((comp["sport"], comp["eventId"], comp.get("sourceCapturedAt")))
                sized, v = add_fee_provenance(dict(comp["sizing"]), now), row["values"]
                review = project_review(conn, saved["id"], comp)
                row["comparison"] = {**comp, "sizing": sized, "id": saved["id"], "fingerprint": saved["fingerprint"],
                                     "quoteStatus": status, **review,
                                     "coverageWarning": comp.get("coverageWarning", "Legacy scan coverage unavailable.")}
                add_quotes(row, source[1].get("h2h") if source else None,
                           [(comp["sportsbook"], comp["sportsbookTeam"], sized["sportsbookStake"])])
                dec = american_to_decimal(comp["americanOdds"])
                v.update(leg_a_book=comp["sportsbook"], leg_a_pick=comp["sportsbookTeam"],
                         leg_a_decimal=dec, leg_a_stake=sized["sportsbookStake"],
                         leg_b_book="Kalshi", leg_b_pick=comp["contractSide"].upper() + ": " + comp["contractQuestion"],
                         leg_b_decimal=1, leg_b_stake=0, ticker=comp["ticker"],
                         contractSide=comp["contractSide"].upper(), bestBidCents=comp.get("bestBidCents"),
                          vwapCents=sized.get("vwap", comp["contractPrice"]) * 100, depth=comp["availableContracts"],
                         contracts=sized["contracts"], feeFactor=.07, feeMultiplier=comp["feeMultiplier"],
                         contractCost=sized["contractCost"], fee=sized["feeEstimate"])
                v.update(
                    requestedContracts=sized.get("requestedContracts"),
                    filledContracts=sized.get("filledContracts", sized["contracts"]),
                    unfilledContracts=sized.get("unfilledContracts"),
                    slippageCents=sized.get("slippageCents"),
                    modelFee=sized.get("modelFee"),
                    feeEvidence=(sized.get("feeNote", "Legacy single-level fee estimate; no ladder reconstruction.")
                                 + ((" " + fee_status["feeSpecWarning"]) if fee_status["feeSpecWarning"] else "")),
                    feeSpecWarning=fee_status["feeSpecWarning"] or None,
                    ladderEvidence=json.dumps(comp.get("ladder"), separators=(",", ":")) if comp.get("ladder") else "Legacy single-level only",
                    allocations=json.dumps(sized.get("allocations"), separators=(",", ":")) if sized.get("allocations") else None,
                    coverageWarning=comp.get("coverageWarning", "Legacy scan coverage unavailable."),
                    researchState=review["researchState"],
                    evidenceVersion=review["evidenceVersion"],
                    reviewEvidence=json.dumps(review.get("review"), separators=(",", ":")) if review.get("review") else "Not reviewed",
                    riskAudit=json.dumps(review["riskAudit"], separators=(",", ":")),
                    riskMin=min(s["net"] for s in review["riskAudit"]),
                )
                if review["settlementStatus"] != "review_required":
                    v["badges"] = "HISTORICAL"
                v["badges"] += " | " + review["researchState"].upper()
                if not comp.get("ladder") or not sized.get("fullySized"):
                    v["badges"] += " | DEPTH UNVERIFIED"
                v["bestPair"] = best_pairs.get(((comp["sport"], comp["eventId"], comp.get("sourceCapturedAt")), "h2h"))
                v["settlement"] += " " + comp["rulesPrimary"] + " " + comp["rulesSecondary"]
                if status == "snapshot":
                    v["badges"] += " | REST SNAPSHOT (NOT VERIFIED FRESH)"
                audit(v, "kalshi")
                result["rows"].append(row)

        if len(result["rows"]) > MAX_ROWS:
            raise ValueError("Sheet exceeds 10,000 rows. Select one event instead.")
        # Event-specific exports cannot safely attribute old alert-only hashes
        # lacking event identity. Omit rather than guess by repeated team names.
        for row in conn.execute("SELECT * FROM seen_arbs ORDER BY last_alerted_at DESC"):
            if not event_id or row["fingerprint"] in known_fps:
                result["alertHistory"].append(dict(row))
        result["scans"] = [dict(row) for row in conn.execute("SELECT * FROM scan_runs ORDER BY id DESC")]
        result["rows"].sort(key=lambda r: (r["values"]["captured"] or "", r["id"]), reverse=True)
        return result
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Read saved comparison sheet only")
    parser.add_argument("--event-id")
    args = parser.parse_args()
    print(json.dumps(read_sheet(args.event_id), allow_nan=False))
