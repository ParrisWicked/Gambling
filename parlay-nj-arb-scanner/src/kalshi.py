"""Bounded, public GET-only Kalshi data access. No credentials or trading routes."""

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

BASE_URL = "https://external-api.kalshi.com/trade-api/v2"
SERIES = {"basketball_nba": "KXNBAGAME", "icehockey_nhl": "KXNHLGAME"}
MAX_MARKET_PAGES = 2
MAX_ORDERBOOKS = 4  # per sport, each explicitly requested scan pass
SNAPSHOT_SECONDS = 30
BOOK_DEPTH = 100


def strict_time(value):
    """Never infer a timezone for financial evidence."""
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo and dt.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None


def number(value) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("Boolean is not a price or quantity.")
    try:
        result = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Invalid numeric value.") from exc
    if not result.is_finite():
        raise ValueError("Non-finite price or quantity.")
    return result


class KalshiClient:
    def __init__(self, opener=None, sleep_fn=time.sleep):
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep_fn

    def _get(self, path, params=None):
        # No caller-provided hosts/URLs, authentication headers, or write verbs.
        url = BASE_URL + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        for attempt in range(2):
            request = urllib.request.Request(
                url, headers={"Accept": "application/json", "User-Agent": "ParlayNJ/kalshi-readonly"},
                method="GET",
            )
            try:
                with self.opener(request, timeout=4) as response:
                    raw = response.read(4 * 1024 * 1024 + 1)
                    if len(raw) > 4 * 1024 * 1024:
                        raise ValueError("Kalshi response exceeded the size limit.")
                    result = json.loads(raw)
                    if not isinstance(result, dict):
                        raise ValueError("Kalshi returned an invalid response.")
                    return result
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt == 0:
                    try:
                        delay = float(exc.headers.get("Retry-After", "1"))
                        if not 0.1 <= delay <= 1:
                            raise ValueError
                    except (TypeError, ValueError):
                        delay = 1
                    self.sleep(delay)
                    continue
                # Do not echo arbitrary remote response bodies.
                raise RuntimeError(f"Kalshi public data returned HTTP {exc.code}.") from None
        raise RuntimeError("Kalshi public data could not be read.")

    def series(self, sport):
        return self._get("/series/" + SERIES[sport])["series"]

    def markets(self, sport):
        result = []
        cursor = None
        for _ in range(MAX_MARKET_PAGES):
            params = {"series_ticker": SERIES[sport], "status": "open", "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            page = self._get("/markets", params)
            markets = page.get("markets")
            if not isinstance(markets, list):
                raise ValueError("Kalshi markets response was not a list.")
            result.extend(m for m in markets if isinstance(m, dict))
            cursor = page.get("cursor")
            if not cursor:
                break
        return result, bool(cursor)

    def orderbook(self, ticker):
        if not re.fullmatch(r"[A-Z0-9-]{1,150}", ticker):
            raise ValueError("Invalid Kalshi market ticker.")
        result = self._get("/markets/" + ticker + "/orderbook", {"depth": BOOK_DEPTH})
        return result, datetime.now(timezone.utc)


def buy_ladder(payload, side):
    """Convert opposite bids to ascending executable asks, bounded to 100 levels.

    Duplicate prices are ambiguous aggregated depth, not additional liquidity.
    Retain the smaller quantity and flag the entire response as incomplete.
    """
    if side not in ("yes", "no"):
        raise ValueError("Contract side must be yes or no.")
    fp = payload.get("orderbook_fp")
    if not isinstance(fp, dict):
        raise ValueError("Kalshi fixed-point orderbook is missing.")
    raw = fp.get("no_dollars" if side == "yes" else "yes_dollars")
    if not isinstance(raw, list):
        raise ValueError("Kalshi orderbook levels are missing.")
    levels, issues = {}, []
    if len(raw) >= BOOK_DEPTH:
        issues.append("100-level cap reached; additional depth is unknown.")
    for item in raw[:BOOK_DEPTH]:
        try:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError()
            bid, size = number(item[0]), number(item[1])
            if not 0 < bid < 1 or size <= 0 or size > 1000000000:
                raise ValueError()
            if bid != bid.quantize(Decimal(".0001")) or size != size.quantize(Decimal(".01")):
                raise ValueError()
            ask, count = Decimal(1) - bid, int(size)
            if ask in levels:
                issues.append("Duplicate price level; smaller depth retained.")
                levels[ask] = min(levels[ask], count)
            else:
                levels[ask] = count
        except (ValueError, InvalidOperation):
            issues.append("Malformed level discarded; depth is incomplete.")
    return {
        "levels": [{"ask": str(p), "available": n} for p, n in sorted(levels.items()) if n > 0],
        "complete": not issues, "issues": list(dict.fromkeys(issues)),
        "depthLimit": BOOK_DEPTH, "provenance": "public_rest_opposite_bids",
    }


def buy_offer(payload, side):
    """Executable-side ASK and whole-contract depth, never a same-side bid.

    Limit sizing to the single best ask level. Fractional size is floored; we
    deliberately do not assume that a larger order fills at this price.
    """
    if side not in ("yes", "no"):
        raise ValueError("Contract side must be yes or no.")
    fp = payload.get("orderbook_fp")
    if not isinstance(fp, dict):
        raise ValueError("Kalshi fixed-point orderbook is missing.")
    levels = fp.get("no_dollars" if side == "yes" else "yes_dollars", [])
    if not isinstance(levels, list):
        raise ValueError("Kalshi orderbook levels are invalid.")
    valid = []
    for level in levels:
        if not isinstance(level, (list, tuple)) or len(level) != 2:
            continue
        try:
            bid, size = number(level[0]), number(level[1])
        except ValueError:
            continue
        if Decimal(0) < bid < Decimal(1) and size >= 1:
            valid.append((bid, int(size)))
    if not valid:
        return None
    bid, size = max(valid, key=lambda item: item[0])
    return {"ask": Decimal(1) - bid, "available": size}
