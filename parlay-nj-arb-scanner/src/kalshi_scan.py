"""Compare saved-scan Parlay quotes with bounded public Kalshi orderbook reads."""

import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from .arb_alert_bot import (
    TOTAL_STAKE, ROUND_STAKE_TO_NEAREST, MIN_ROI_PCT, NJ_BOOKS,
    _american_price, _as_utc_datetime, _event_is_pre_game, _safe_error,
    classify_quote_freshness,
)
from .ladder_math import optimize_ladder
from .kalshi import SERIES, MAX_ORDERBOOKS, SNAPSHOT_SECONDS, buy_offer, buy_ladder, number, strict_time
from .settlement_review import COMPLETION
from .kalshi_matching import game_key, match_market


def sportsbook_quotes(event, books, now):
    home, away = event.get("home_team"), event.get("away_team")
    if not home or not away or home == away:
        return []
    best = {}
    for book in event.get("bookmakers", []) or []:
        if not isinstance(book, dict) or book.get("key") not in books:
            continue
        for market in book.get("markets", []) or []:
            if not isinstance(market, dict) or market.get("key") != "h2h":
                continue
            outcomes = market.get("outcomes", [])
            if not isinstance(outcomes, list) or len(outcomes) != 2:
                continue
            if not all(isinstance(o, dict) for o in outcomes) or {o.get("name") for o in outcomes} != {home, away}:
                continue
            for out in outcomes:
                price = _american_price(out.get("price"))
                fresh = classify_quote_freshness(market, out, event, now)
                if price is None or fresh == "stale":
                    continue
                key = (book["key"], out["name"])
                if key in best and price <= best[key]["price"]:
                    continue
                raw_time = next((v for v in (out.get("last_update"), market.get("last_update"), event.get("last_update")) if v is not None and str(v).strip()), None)
                parsed = strict_time(raw_time)
                if not parsed:
                    fresh = "unknown"
                best[key] = {"book": book["key"], "team": out["name"], "price": price,
                             "freshness": fresh, "quoteTime": parsed.isoformat() if parsed else None}
    return list(best.values())


def scan_sport(client, conn, sport, events, books=NJ_BOOKS, now=None):
    """Called only during explicit scanner operation; never from a dashboard GET."""
    if sport not in SERIES:
        return
    observed = now or datetime.now(timezone.utc)
    note = []
    matched = 0
    saved = 0
    status = "ok"
    inserted = []
    try:
        series = client.series(sport)
        if series.get("fee_type") not in ("quadratic", "quadratic_with_maker_fees"):
            raise ValueError("Unsupported Kalshi fee schedule; no comparisons calculated.")
        multiplier = number(series.get("fee_multiplier"))
        if not 0 <= multiplier <= 10:
            raise ValueError("Invalid Kalshi fee multiplier.")
        terms = str(series.get("contract_terms_url", ""))
        parsed_terms = urlparse(terms)
        if parsed_terms.scheme != "https" or parsed_terms.hostname != "assets.kalshi.com":
            terms = f"https://kalshi.com/markets/{SERIES[sport].lower()}"
        markets, truncated = client.markets(sport)
        if truncated:
            note.append("Discovery reached the two-page limit; coverage is incomplete.")
        eligible = [e for e in events if isinstance(e, dict) and _event_is_pre_game(e, observed)]
        keys = Counter(game_key(sport, e) for e in eligible)
        # No matching if two distinct sportsbook games share teams and local date.
        eligible = [e for e in eligible if game_key(sport, e) and keys[game_key(sport, e)] == 1]
        matches = []
        for event in eligible:
            quotes = sportsbook_quotes(event, books, observed)
            if not quotes:
                continue
            for market in markets:
                yes_team = match_market(sport, event, market)
                if yes_team:
                    matches.append((event, market, yes_team, quotes))
        # Earliest game first; cap remote reads explicitly and report truncation.
        matches.sort(key=lambda m: (m[0]["commence_time"], m[1]["ticker"]))
        if len(matches) > MAX_ORDERBOOKS:
            note.append(f"Orderbook limit reached: checked {MAX_ORDERBOOKS} of {len(matches)} matched markets.")
        for event, market, yes_team, quotes in matches[:MAX_ORDERBOOKS]:
            try:
                orderbook, received = client.orderbook(market["ticker"])
                received = strict_time(received)
                if not received:
                    raise ValueError("Orderbook receipt timestamp has no verified timezone.")
                if _as_utc_datetime(event["commence_time"]) <= received:
                    continue
                matched += 1
                for quote in quotes:
                    side = "no" if quote["team"] == yes_team else "yes"
                    ladder = buy_ladder(orderbook, side)
                    if not ladder["levels"]:
                        continue
                    offer = {"ask": number(ladder["levels"][0]["ask"]),
                             "available": sum(l["available"] for l in ladder["levels"])}
                    if not ladder["complete"]:
                        note.extend(ladder["issues"])
                    opposite_offer = buy_offer(orderbook, "yes" if side == "no" else "no")
                    sized = optimize_ladder(
                        TOTAL_STAKE, quote["price"], ladder,
                        multiplier, ROUND_STAKE_TO_NEAREST, series["fee_type"],
                    )
                    if sized is None:
                        continue
                    payload = {
                        "eventId": str(event["id"]), "sport": sport,
                        "ladder": ladder, "evidenceSchema": 2,
                        "sourceCapturedAt": observed.isoformat(),
                        "matchup": f"{event['away_team']} @ {event['home_team']}",
                        "startTime": event["commence_time"], "observedAt": received.isoformat(),
                        "sportsbook": quote["book"], "sportsbookTeam": quote["team"],
                        "americanOdds": quote["price"], "sportsbookFreshness": quote["freshness"],
                        "sportsbookQuoteTime": quote["quoteTime"],
                        "ticker": market["ticker"], "contractSide": side,
                        "contractQuestion": market.get("title") or market.get("yes_sub_title") or market["ticker"],
                        "yesTeam": yes_team, "contractPrice": float(offer["ask"]),
                        "bestBidCents": float((1 - opposite_offer["ask"]) * 100) if opposite_offer else None,
                        "availableContracts": offer["available"], "feeMultiplier": float(multiplier),
                        "feeType": series["fee_type"], "rulesPrimary": market["rules_primary"],
                        "rulesSecondary": market["rules_secondary"],
                        "contractTermsUrl": terms,
                        "snapshotExpiresAt": (received + timedelta(seconds=SNAPSHOT_SECONDS)).isoformat(),
                        "classification": "potential_arbitrage" if sized["minProfit"] > 0 and sized["roiPct"] >= MIN_ROI_PCT else "hedge",
                        "settlementStatus": "review_required", "sizing": sized,
                        "warning": "Conditional saved-depth simulation only. REST receipt time is not a quote-update timestamp; fills are not guaranteed. " + COMPLETION,
                    }
                    # Quotes changing creates a distinct historical estimate; rereads
                    # of identical offers update a single observation.
                    canonical = json.dumps([
                        sport, str(event["id"]), quote["book"], quote["team"], quote["price"],
                        quote["quoteTime"], quote["freshness"],
                        market["ticker"], side, ladder, str(multiplier), series["fee_type"],
                        received.isoformat(), observed.isoformat(),
                        market["rules_primary"], market["rules_secondary"], terms,
                    ], separators=(",", ":"))
                    fingerprint = hashlib.sha256(canonical.encode()).hexdigest()
                    conn.execute(
                        """INSERT INTO hedge_comparisons(fingerprint,sport,observed_at,payload)
                        VALUES(?,?,?,?) ON CONFLICT(fingerprint) DO NOTHING""",
                        (fingerprint, sport, received.isoformat(), json.dumps(payload, allow_nan=False)),
                    )
                    inserted.append(fingerprint)
                    saved += 1
            except Exception as exc:
                note.append(_safe_error(exc)[:200])
        if note:
            status = "partial"
        message = " ".join(note)[:1000] or "Public snapshot complete. Settlement rules still require manual review."
    except Exception as exc:
        status, message = "error", _safe_error(exc)[:500]
    conn.execute(
        """INSERT INTO kalshi_scan_runs(ran_at,sport,status,markets_matched,comparisons_saved,message)
        VALUES(?,?,?,?,?,?)""",
        (observed.isoformat(), sport, status, matched, saved, message),
    )
    # Final scan-wide coverage accompanies every saved row, including failures
    # occurring after an earlier market was captured.
    coverage = f"{sport}: {status}. {message}"
    for fingerprint in inserted:
        conn.execute("""UPDATE hedge_comparisons SET payload=json_set(payload,'$.coverageWarning',?)
                        WHERE fingerprint=? AND json_extract(payload,'$.coverageWarning') IS NULL""",
                     (coverage, fingerprint))
    conn.commit()
    print(f"[KALSHI] {sport}: {status} | {matched} markets | {saved} comparisons | {message}")
