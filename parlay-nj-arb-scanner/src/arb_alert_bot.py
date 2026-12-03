"""Observation-only, pre-game arbitrage scanner for ParlayAPI odds.

This module reads odds and may send informational Discord webhooks. It does not
place wagers or automate sportsbook accounts.
"""

import argparse
import fcntl
import hashlib
import json
import math
import os
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:  # Also supports the documented `python src/arb_alert_bot.py` command.
    from .store import SCHEMA_VERSION, RECOVERY_WINDOW, connect_store, validate_store
except ImportError:
    from store import SCHEMA_VERSION, RECOVERY_WINDOW, connect_store, validate_store

SPORTS = [
    "basketball_nba",
    "icehockey_nhl",
    "americanfootball_nfl",
    "baseball_mlb",
]
NJ_BOOKS = ["draftkings", "fanduel", "betmgm", "caesars"]
TOTAL_STAKE = 100.00
MIN_ROI_PCT = 0.50
MIN_ROI_IMPROVEMENT_PCT = 0.50
DEDUP_WINDOW_MINUTES = 120
MAX_QUOTE_AGE_SECONDS = 300
MAX_FUTURE_SKEW_SECONDS = 30
ROUND_STAKE_TO_NEAREST = 1.0  # 0.01 for cents, 1.0 for whole dollars
LOCK_STALE_FILE_SECONDS = 60


def runtime_path(variable: str, default: str) -> str:
    """Resolve relative runtime files consistently beside the scanner project."""
    value = os.environ.get(variable, default).strip()
    if not value:
        raise ValueError(f"{variable} must not be empty.")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    return str(path)


def is_valid_number(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


def american_to_decimal(odds: int | float) -> float:
    if not is_valid_number(odds):
        raise ValueError(f"Non-numeric American odds: {odds!r}")
    value = float(odds)
    if value == 0:
        raise ValueError(f"Invalid American odds: {odds}")
    if value > 0:
        return 1.0 + value / 100.0
    return 1.0 + 100.0 / abs(value)


def _as_utc_datetime(value: Any) -> datetime | None:
    """Parse an ISO-8601 value or Unix timestamp into an aware UTC datetime."""
    try:
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, bool):
            return None
        elif isinstance(value, (int, float)):
            if not math.isfinite(float(value)):
                return None
            parsed = datetime.fromtimestamp(float(value), tz=timezone.utc)
        else:
            text = str(value).strip()
            if not text:
                return None
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (OverflowError, OSError, TypeError, ValueError):
        return None


def classify_quote_freshness(
    market: dict,
    outcome: dict,
    event: dict,
    now: datetime | None = None,
    max_age_seconds: int = MAX_QUOTE_AGE_SECONDS,
) -> str:
    """Return fresh, stale, or unknown; a missing timestamp is never fresh."""
    ref_now = _as_utc_datetime(now or datetime.now(timezone.utc))
    if ref_now is None:
        return "unknown"

    timestamp = None
    for candidate in (
        outcome.get("last_update"),
        market.get("last_update"),
        event.get("last_update"),
    ):
        if candidate is not None and str(candidate).strip():
            timestamp = candidate
            break
    if timestamp is None:
        return "unknown"

    updated_at = _as_utc_datetime(timestamp)
    if updated_at is None:
        return "unknown"

    age_seconds = (ref_now - updated_at).total_seconds()
    if age_seconds < -MAX_FUTURE_SKEW_SECONDS:
        return "unknown"
    return "fresh" if age_seconds <= max_age_seconds else "stale"


def _event_is_pre_game(event: dict, now: datetime) -> bool:
    start = _as_utc_datetime(event.get("commence_time"))
    ref_now = _as_utc_datetime(now)
    return start is not None and ref_now is not None and start > ref_now


def round_stake(amount: float, step: float) -> float:
    if not is_valid_number(amount) or amount < 0:
        raise ValueError("Stake amount must be a finite, non-negative number.")
    if not is_valid_number(step):
        raise ValueError("Stake rounding step must be finite.")
    if step <= 0:
        return round(float(amount), 2)
    return round(round(float(amount) / float(step)) * float(step), 2)


def init_db(db_path: str, *, allow_create: bool = True) -> sqlite3.Connection:
    # Runtime callers MUST use allow_create=False. Creation is only for explicit
    # operator initialization and isolated offline fixtures.
    conn = connect_store(db_path, create=allow_create)
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        version_row = conn.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        try:
            current_version = int(version_row[0]) if version_row else 0
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Database schema version is invalid.") from exc

        if current_version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema version {current_version} is newer than "
                f"this scanner supports ({SCHEMA_VERSION})."
            )

        if current_version == SCHEMA_VERSION:
            validate_store(conn)
            conn.commit()
            return conn
        if not allow_create and not version_row:
            raise RuntimeError("Uninitialized scanner store. Restore a backup or explicitly initialize a new store.")

        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS seen_arbs (
                fingerprint TEXT PRIMARY KEY,
                sport TEXT NOT NULL DEFAULT '',
                matchup TEXT NOT NULL DEFAULT '',
                market_label TEXT NOT NULL DEFAULT '',
                book_a TEXT NOT NULL DEFAULT '',
                side_a TEXT NOT NULL DEFAULT '',
                price_a INTEGER NOT NULL DEFAULT 0,
                book_b TEXT NOT NULL DEFAULT '',
                side_b TEXT NOT NULL DEFAULT '',
                price_b INTEGER NOT NULL DEFAULT 0,
                roi_pct REAL NOT NULL DEFAULT 0,
                real_profit REAL NOT NULL DEFAULT 0,
                last_alerted_at TEXT NOT NULL DEFAULT '',
                alert_count INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        _ensure_columns(
            conn,
            "seen_arbs",
            {
                "sport": "TEXT NOT NULL DEFAULT ''",
                "matchup": "TEXT NOT NULL DEFAULT ''",
                "market_label": "TEXT NOT NULL DEFAULT ''",
                "book_a": "TEXT NOT NULL DEFAULT ''",
                "side_a": "TEXT NOT NULL DEFAULT ''",
                "price_a": "INTEGER NOT NULL DEFAULT 0",
                "book_b": "TEXT NOT NULL DEFAULT ''",
                "side_b": "TEXT NOT NULL DEFAULT ''",
                "price_b": "INTEGER NOT NULL DEFAULT 0",
                "roi_pct": "REAL NOT NULL DEFAULT 0",
                "real_profit": "REAL NOT NULL DEFAULT 0",
                "last_alerted_at": "TEXT NOT NULL DEFAULT ''",
                "alert_count": "INTEGER NOT NULL DEFAULT 1",
            },
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS scan_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ran_at TEXT NOT NULL,
                sport TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'ok',
                events_found INTEGER NOT NULL DEFAULT 0,
                arbs_detected INTEGER NOT NULL DEFAULT 0,
                new_alerts_sent INTEGER NOT NULL DEFAULT 0,
                credits_used INTEGER,
                credits_remaining INTEGER,
                error_message TEXT
            )
            """
        )
        _ensure_columns(
            conn,
            "scan_runs",
            {
                "ran_at": "TEXT NOT NULL DEFAULT ''",
                "sport": "TEXT NOT NULL DEFAULT ''",
                "status": "TEXT NOT NULL DEFAULT 'ok'",
                "events_found": "INTEGER NOT NULL DEFAULT 0",
                "arbs_detected": "INTEGER NOT NULL DEFAULT 0",
                "new_alerts_sent": "INTEGER NOT NULL DEFAULT 0",
                "credits_used": "INTEGER",
                "credits_remaining": "INTEGER",
                "error_message": "TEXT",
            },
        )
        # Version 2 retains opportunities independently of webhook delivery.
        if current_version < 2:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fingerprint TEXT NOT NULL,
                    sport TEXT NOT NULL,
                    matchup TEXT NOT NULL,
                    market_label TEXT NOT NULL,
                    start_time TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    UNIQUE (sport, fingerprint)
                )
                """
            )
        if current_version < 3:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS hedge_comparisons(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT NOT NULL UNIQUE,
                    sport TEXT NOT NULL, observed_at TEXT NOT NULL, payload TEXT NOT NULL
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS kalshi_scan_runs(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, ran_at TEXT NOT NULL,
                    sport TEXT NOT NULL, status TEXT NOT NULL,
                    markets_matched INTEGER NOT NULL, comparisons_saved INTEGER NOT NULL,
                    message TEXT NOT NULL
                )
            """)
        if current_version < 4:
            had_jobs = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dashboard_scan_jobs'"
            ).fetchone()
            conn.execute("""CREATE TABLE IF NOT EXISTS dashboard_scan_jobs (
                id TEXT PRIMARY KEY, started REAL NOT NULL, finished REAL,
                state TEXT NOT NULL, pid INTEGER, birth TEXT,
                message TEXT NOT NULL, baseline INTEGER NOT NULL
            )""")
            # Legacy stores without a ledger cannot prove there were no recent
            # paid attempts. Do not grant a fresh quota during migration.
            if current_version and not had_jobs:
                conn.execute(
                    "INSERT OR REPLACE INTO schema_meta(key,value) VALUES ('recovery_hold_until',?)",
                    (str(time.time() + RECOVERY_WINDOW),),
                )
        if current_version < 5:
            if __package__:
                from .sheet_snapshots import migrate_table
            else:
                from sheet_snapshots import migrate_table
            migrate_table(conn)
        if current_version < 6:
            if __package__:
                from .spending_schema import migrate_tables
            else:
                from spending_schema import migrate_tables
            # Existing stores start without a reconciliation checkpoint, so
            # paid scans stay blocked until an operator verifies usage.
            migrate_tables(conn)
        if current_version < 7:
            conn.execute("""CREATE TABLE IF NOT EXISTS settlement_reviews(
                comparison_id INTEGER PRIMARY KEY REFERENCES hedge_comparisons(id),
                payload TEXT NOT NULL
            )""")
        if current_version < 8:
            conn.execute("""CREATE TABLE IF NOT EXISTS ledger_accounts(
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                platform TEXT NOT NULL CHECK(platform IN ('sportsbook','exchange','cash')),
                opening_balance_cents INTEGER NOT NULL,
                opening_at TEXT NOT NULL,
                cash_verified INTEGER NOT NULL DEFAULT 0 CHECK(cash_verified IN (0,1)),
                exposure_limit_cents INTEGER CHECK(exposure_limit_cents IS NULL OR exposure_limit_cents >= 0),
                timezone TEXT NOT NULL DEFAULT 'UTC',
                idempotency_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE(platform, name)
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS ledger_positions(
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES ledger_accounts(id),
                group_id TEXT,
                kind TEXT NOT NULL CHECK(kind IN ('sportsbook_bet','kalshi_fill')),
                status TEXT NOT NULL CHECK(status IN ('draft','open','settled','void','reversed')),
                event TEXT NOT NULL DEFAULT '',
                market TEXT NOT NULL DEFAULT '',
                selection TEXT NOT NULL DEFAULT '',
                external_ref TEXT,
                placed_at TEXT NOT NULL,
                stake_cents INTEGER NOT NULL CHECK(stake_cents > 0),
                fee_cents INTEGER NOT NULL DEFAULT 0 CHECK(fee_cents >= 0),
                payout_cents INTEGER CHECK(payout_cents IS NULL OR payout_cents >= 0),
                outcome TEXT CHECK(outcome IS NULL OR outcome IN ('win','loss','push','void','partial')),
                tax_category TEXT NOT NULL DEFAULT 'unknown',
                tax_reviewed INTEGER NOT NULL DEFAULT 0 CHECK(tax_reviewed IN (0,1)),
                evidence_ref TEXT,
                idempotency_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS ledger_entries(
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES ledger_accounts(id),
                kind TEXT NOT NULL CHECK(kind IN ('deposit','withdrawal','position_stake','position_fee','settlement_payout','fee','adjustment','reversal')),
                amount_cents INTEGER NOT NULL,
                position_id TEXT REFERENCES ledger_positions(id),
                occurred_at TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'unknown',
                category_reviewed INTEGER NOT NULL DEFAULT 0 CHECK(category_reviewed IN (0,1)),
                evidence_ref TEXT,
                reversal_of TEXT UNIQUE REFERENCES ledger_entries(id),
                idempotency_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS ledger_entries_account_date ON ledger_entries(account_id, occurred_at)")
            conn.execute("CREATE INDEX IF NOT EXISTS ledger_positions_account_status ON ledger_positions(account_id, status)")
        if current_version < 9:
            _ensure_columns(conn, "ledger_positions", {
                "tax_reviewed": "INTEGER NOT NULL DEFAULT 0 CHECK(tax_reviewed IN (0,1))",
            })
            _ensure_columns(conn, "ledger_entries", {
                "category_reviewed": "INTEGER NOT NULL DEFAULT 0 CHECK(category_reviewed IN (0,1))",
            })
        conn.execute(
            """
            INSERT INTO schema_meta (key, value)
            VALUES ('schema_version', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (str(SCHEMA_VERSION),),
        )
        validate_store(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        raise
    return conn


def _ensure_columns(
    conn: sqlite3.Connection, table: str, definitions: dict[str, str]
) -> None:
    existing = {
        row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    }
    for column, definition in definitions.items():
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def _canonical_point(point: Any) -> int | float | None:
    if point is None:
        return None
    if is_valid_number(point):
        value = float(point)
        return int(value) if value.is_integer() else value
    return str(point).strip()


def fingerprint_arb(
    sport: str, event_id: str, market_key: str, line_key: str, arb: dict
) -> str:
    legs = [
        {
            "book": str(arb["book_a"]).strip().lower(),
            "side": str(arb["side_a"]).strip().casefold(),
            "point": _canonical_point(arb.get("point_a")),
        },
        {
            "book": str(arb["book_b"]).strip().lower(),
            "side": str(arb["side_b"]).strip().casefold(),
            "point": _canonical_point(arb.get("point_b")),
        },
    ]
    legs.sort(
        key=lambda leg: (
            leg["book"],
            leg["side"],
            str(leg["point"]),
        )
    )
    canonical = {
        "sport": str(sport).strip().lower(),
        "event_id": str(event_id).strip(),
        "market": str(market_key).strip().lower(),
        "line": str(line_key).strip().casefold(),
        "legs": legs,
    }
    raw = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def should_send_alert(
    conn: sqlite3.Connection,
    fingerprint: str,
    new_roi_pct: float,
    window_minutes: int = DEDUP_WINDOW_MINUTES,
    now: datetime | None = None,
) -> bool:
    row = conn.execute(
        "SELECT roi_pct, last_alerted_at FROM seen_arbs WHERE fingerprint = ?",
        (fingerprint,),
    ).fetchone()
    if not row:
        return True

    ref_now = _as_utc_datetime(now or datetime.now(timezone.utc))
    last_alerted = _as_utc_datetime(row[1])
    if ref_now is None or last_alerted is None:
        return True
    expired = last_alerted <= ref_now - timedelta(minutes=window_minutes)
    try:
        improved = (
            float(new_roi_pct) - float(row[0])
        ) >= MIN_ROI_IMPROVEMENT_PCT
    except (TypeError, ValueError):
        improved = False
    return expired or improved


def record_alert(
    conn: sqlite3.Connection,
    fingerprint: str,
    sport: str,
    matchup: str,
    market_label: str,
    arb: dict,
    now: datetime | None = None,
) -> None:
    alerted_at = (
        _as_utc_datetime(now or datetime.now(timezone.utc))
        or datetime.now(timezone.utc)
    ).isoformat()
    conn.execute(
        """
        INSERT INTO seen_arbs (
            fingerprint, sport, matchup, market_label, book_a, side_a, price_a,
            book_b, side_b, price_b, roi_pct, real_profit, last_alerted_at,
            alert_count
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
        ON CONFLICT(fingerprint) DO UPDATE SET
            matchup = excluded.matchup,
            market_label = excluded.market_label,
            book_a = excluded.book_a,
            side_a = excluded.side_a,
            price_a = excluded.price_a,
            book_b = excluded.book_b,
            side_b = excluded.side_b,
            price_b = excluded.price_b,
            roi_pct = excluded.roi_pct,
            real_profit = excluded.real_profit,
            last_alerted_at = excluded.last_alerted_at,
            alert_count = seen_arbs.alert_count + 1
        """,
        (
            fingerprint,
            sport,
            matchup,
            market_label,
            arb["book_a"],
            arb["side_a"],
            arb["price_a"],
            arb["book_b"],
            arb["side_b"],
            arb["price_b"],
            arb["roi_pct"],
            arb["real_profit"],
            alerted_at,
        ),
    )
    conn.commit()


def build_discord_payload(
    sport: str, matchup: str, start_time: str, market_label: str, arb: dict
) -> dict:
    is_fresh = arb.get("freshness") == "fresh"
    quote_note = (
        "Both quote timestamps were recent according to the feed."
        if is_fresh
        else (
            "INFORMATIONAL — quote age is unknown. Verify the live line before "
            "making any decision."
        )
    )
    title_prefix = (
        "Potential arbitrage"
        if is_fresh
        else "Unverified potential opportunity"
    )
    return {
        "allowed_mentions": {"parse": []},
        "embeds": [
            {
                "title": (
                    f"{title_prefix} (normal-settlement assumption): "
                    f"+{arb['roi_pct']:.2f}% estimated ROI "
                    f"(${arb['real_profit']:.2f} minimum net)"
                ),
                "description": (
                    f"**{matchup}**\n"
                    f"Sport: `{sport}` | Market: `{market_label}` | "
                    f"Start: `{start_time}`\n"
                    f"*{quote_note}*\n\n"
                    "**Observation only:** no wagers are placed. Verify current "
                    "odds, limits, and each sportsbook's settlement rules."
                ),
                "color": 3066993 if is_fresh else 16753920,
                "fields": [
                    {
                        "name": f"Leg A — {arb['book_a'].upper()}",
                        "value": (
                            f"{arb['side_a']} (`{arb['price_a']:+d}`)\n"
                            f"Stake: **${arb['stake_a']:.2f}**"
                        ),
                        "inline": True,
                    },
                    {
                        "name": f"Leg B — {arb['book_b'].upper()}",
                        "value": (
                            f"{arb['side_b']} (`{arb['price_b']:+d}`)\n"
                            f"Stake: **${arb['stake_b']:.2f}**"
                        ),
                        "inline": True,
                    },
                    {
                        "name": (
                            f"Post-rounding outcomes "
                            f"(target ${arb.get('target_stake', TOTAL_STAKE):.2f})"
                        ),
                        "value": (
                            f"Target total stake: "
                            f"**${arb.get('target_stake', TOTAL_STAKE):.2f}**\n"
                            f"Actual total outlay: "
                            f"**${arb['total_rounded_stake']:.2f}**\n"
                            f"If A wins: **${arb['net_if_a_wins']:+.2f}** | "
                            f"If B wins: **${arb['net_if_b_wins']:+.2f}**"
                        ),
                        "inline": False,
                    },
                ],
            }
        ]
    }


def send_discord_alert(
    webhook_url: str,
    sport: str,
    matchup: str,
    start_time: str,
    market_label: str,
    arb: dict,
    sleep_fn: Callable[[float], None] | None = None,
    urlopen_fn: Callable[..., Any] | None = None,
) -> bool:
    if not webhook_url:
        print("[WARN] DISCORD_WEBHOOK_URL is empty; alert not marked sent.")
        return False

    sleep = sleep_fn or time.sleep
    open_url = urlopen_fn or urllib.request.urlopen
    payload = build_discord_payload(sport, matchup, start_time, market_label, arb)
    body = json.dumps(payload).encode("utf-8")

    # At most one retry; the server-provided delay is capped at 30 seconds.
    for attempt in range(2):
        request = urllib.request.Request(
            webhook_url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "ParlayAPI-NJ-ArbBot/3.1",
            },
            method="POST",
        )
        try:
            with open_url(request, timeout=15) as response:
                return response.status in (200, 204)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt == 0:
                retry_after = 2.0
                try:
                    header_value = (
                        exc.headers.get("Retry-After") if exc.headers else None
                    )
                    parsed_delay = float(header_value)
                    if math.isfinite(parsed_delay):
                        retry_after = max(0.1, min(parsed_delay, 30.0))
                except (TypeError, ValueError):
                    pass
                print(
                    "[WARN] Discord rate limit (429); retrying once after "
                    f"{retry_after:.1f}s."
                )
                sleep(retry_after)
                continue
            print(f"[WARN] Discord HTTP {exc.code}; alert was not marked sent.")
            return False
        except Exception as exc:
            print(
                "[WARN] Discord request failed "
                f"({type(exc).__name__}); alert was not marked sent."
            )
            return False
    return False


def _american_price(value: Any) -> int | None:
    if not is_valid_number(value):
        return None
    number = float(value)
    if number == 0 or not number.is_integer():
        return None
    return int(number)


def best_cross_book_pair(
    quotes_side_a: list[dict],
    quotes_side_b: list[dict],
    total_stake: float = TOTAL_STAKE,
    round_step: float = ROUND_STAKE_TO_NEAREST,
    min_roi_pct: float = MIN_ROI_PCT,
) -> dict | None:
    if not is_valid_number(total_stake) or total_stake <= 0:
        raise ValueError("Total stake must be a finite, positive number.")
    if not is_valid_number(min_roi_pct):
        raise ValueError("Minimum ROI must be finite.")

    best = None
    for quote_a in quotes_side_a:
        price_a = _american_price(quote_a.get("price"))
        if price_a is None or quote_a.get("freshness") == "stale":
            continue
        decimal_a = american_to_decimal(price_a)

        for quote_b in quotes_side_b:
            price_b = _american_price(quote_b.get("price"))
            if price_b is None or quote_b.get("freshness") == "stale":
                continue
            if str(quote_a.get("book", "")).strip().lower() == str(
                quote_b.get("book", "")
            ).strip().lower():
                continue

            decimal_b = american_to_decimal(price_b)
            implied_probability = 1 / decimal_a + 1 / decimal_b
            if implied_probability >= 1:
                continue

            stake_a = round_stake(
                total_stake / (decimal_a * implied_probability), round_step
            )
            stake_b = round_stake(
                total_stake / (decimal_b * implied_probability), round_step
            )
            if stake_a <= 0 or stake_b <= 0:
                continue

            actual_outlay = round(stake_a + stake_b, 2)
            net_if_a_wins = round(stake_a * decimal_a - actual_outlay, 2)
            net_if_b_wins = round(stake_b * decimal_b - actual_outlay, 2)
            real_profit = min(net_if_a_wins, net_if_b_wins)
            real_roi_pct = real_profit / actual_outlay * 100
            if real_roi_pct < min_roi_pct or real_profit <= 0:
                continue

            candidate = {
                "side_a": str(quote_a["side"]),
                "book_a": str(quote_a["book"]),
                "price_a": price_a,
                "point_a": quote_a.get("point"),
                "stake_a": stake_a,
                "target_stake": float(total_stake),
                "side_b": str(quote_b["side"]),
                "book_b": str(quote_b["book"]),
                "price_b": price_b,
                "point_b": quote_b.get("point"),
                "stake_b": stake_b,
                "total_rounded_stake": actual_outlay,
                "net_if_a_wins": net_if_a_wins,
                "net_if_b_wins": net_if_b_wins,
                "real_profit": real_profit,
                "roi_pct": round(real_roi_pct, 2),
                "freshness": (
                    "fresh"
                    if quote_a.get("freshness") == quote_b.get("freshness") == "fresh"
                    else "unknown"
                ),
                "fresh_until": (
                    min(quote_a["fresh_until"], quote_b["fresh_until"])
                    if quote_a.get("fresh_until") and quote_b.get("fresh_until")
                    else None
                ),
            }
            if best is None or (
                candidate["roi_pct"], candidate["real_profit"]
            ) > (best["roi_pct"], best["real_profit"]):
                best = candidate
    return best


def _quote(
    book: str, side: str, price: Any, point: Any, freshness: str,
    market: dict | None = None, outcome: dict | None = None,
    event: dict | None = None,
) -> dict | None:
    normalized_price = _american_price(price)
    if normalized_price is None:
        return None
    fresh_until = None
    if freshness == "fresh":
        for source in (outcome or {}, market or {}, event or {}):
            candidate = source.get("last_update")
            if candidate is not None and str(candidate).strip():
                timestamp = _as_utc_datetime(candidate)
                if timestamp:
                    fresh_until = (
                        timestamp + timedelta(seconds=MAX_QUOTE_AGE_SECONDS)
                    ).isoformat()
                break
    return {
        "book": book,
        "side": side,
        "price": normalized_price,
        "point": point,
        "freshness": freshness,
        "fresh_until": fresh_until,
    }


def extract_arbs_from_event(
    sport: str,
    event: dict,
    books: set[str] | list[str] = NJ_BOOKS,
    now: datetime | None = None,
) -> list[tuple[str, str, dict]]:
    if not isinstance(event, dict):
        return []
    ref_now = _as_utc_datetime(now or datetime.now(timezone.utc))
    if ref_now is None or not _event_is_pre_game(event, ref_now):
        return []

    event_id = str(event.get("id", "")).strip()
    home_team = str(event.get("home_team", "")).strip()
    away_team = str(event.get("away_team", "")).strip()
    if not event_id or not home_team or not away_team or home_team == away_team:
        return []

    allowed_books = {str(book).strip().lower() for book in books}
    h2h_by_team: dict[str, list[dict]] = {home_team: [], away_team: []}
    spread_pairs: dict[tuple[str, float, str], dict[str, list[dict]]] = {}

    for bookmaker in event.get("bookmakers", []) or []:
        if not isinstance(bookmaker, dict):
            continue
        book_key = str(bookmaker.get("key", "")).strip().lower()
        if book_key not in allowed_books:
            continue

        for market in bookmaker.get("markets", []) or []:
            if not isinstance(market, dict):
                continue
            market_key = market.get("key")
            outcomes = market.get("outcomes", []) or []

            if market_key == "h2h" and len(outcomes) == 2:
                if not all(isinstance(outcome, dict) for outcome in outcomes):
                    continue
                names = [str(outcome.get("name", "")).strip() for outcome in outcomes]
                if set(names) != {home_team, away_team}:
                    continue
                for outcome in outcomes:
                    side = str(outcome.get("name", "")).strip()
                    freshness = classify_quote_freshness(
                        market, outcome, event, now=ref_now
                    )
                    if freshness == "stale":
                        continue
                    quote = _quote(
                        book_key, side, outcome.get("price"), None, freshness,
                        market, outcome, event,
                    )
                    if quote:
                        h2h_by_team[side].append(quote)

            elif market_key == "spreads" and len(outcomes) == 2:
                if not all(isinstance(outcome, dict) for outcome in outcomes):
                    continue
                outcome_0, outcome_1 = outcomes
                name_0 = str(outcome_0.get("name", "")).strip()
                name_1 = str(outcome_1.get("name", "")).strip()
                point_0, point_1 = outcome_0.get("point"), outcome_1.get("point")
                if {name_0, name_1} != {home_team, away_team}:
                    continue
                if not (is_valid_number(point_0) and is_valid_number(point_1)):
                    continue
                point_0, point_1 = float(point_0), float(point_1)
                if round(point_0 + point_1, 4) != 0 or point_0 == 0:
                    continue

                if point_0 < 0:
                    favorite_team, favorite_point, favorite_outcome = (
                        name_0,
                        abs(point_0),
                        outcome_0,
                    )
                    underdog_team, underdog_point, underdog_outcome = (
                        name_1,
                        abs(point_1),
                        outcome_1,
                    )
                else:
                    favorite_team, favorite_point, favorite_outcome = (
                        name_1,
                        abs(point_1),
                        outcome_1,
                    )
                    underdog_team, underdog_point, underdog_outcome = (
                        name_0,
                        abs(point_0),
                        outcome_0,
                    )

                pair_key = (
                    favorite_team,
                    round(favorite_point, 4),
                    underdog_team,
                )
                pair = spread_pairs.setdefault(pair_key, {"fav": [], "dog": []})
                favorite_freshness = classify_quote_freshness(
                    market, favorite_outcome, event, now=ref_now
                )
                underdog_freshness = classify_quote_freshness(
                    market, underdog_outcome, event, now=ref_now
                )
                if favorite_freshness != "stale":
                    quote = _quote(
                        book_key,
                        f"{favorite_team} {-favorite_point:+g}",
                        favorite_outcome.get("price"),
                        -favorite_point,
                        favorite_freshness,
                        market, favorite_outcome, event,
                    )
                    if quote:
                        pair["fav"].append(quote)
                if underdog_freshness != "stale":
                    quote = _quote(
                        book_key,
                        f"{underdog_team} {underdog_point:+g}",
                        underdog_outcome.get("price"),
                        underdog_point,
                        underdog_freshness,
                        market, underdog_outcome, event,
                    )
                    if quote:
                        pair["dog"].append(quote)

    results: list[tuple[str, str, dict]] = []
    for quotes in h2h_by_team.values():
        quotes.sort(key=lambda quote: quote["price"], reverse=True)
    moneyline = best_cross_book_pair(
        h2h_by_team[home_team], h2h_by_team[away_team]
    )
    if moneyline:
        fingerprint = fingerprint_arb(
            sport, event_id, "h2h", "moneyline", moneyline
        )
        results.append(("Moneyline (H2H)", fingerprint, moneyline))

    for (favorite_team, line, underdog_team), sides in spread_pairs.items():
        sides["fav"].sort(key=lambda quote: quote["price"], reverse=True)
        sides["dog"].sort(key=lambda quote: quote["price"], reverse=True)
        spread = best_cross_book_pair(sides["fav"], sides["dog"])
        if spread:
            line_label = (
                f"{favorite_team} -{line:g} vs {underdog_team} +{line:g}"
            )
            fingerprint = fingerprint_arb(
                sport, event_id, "spreads", line_label, spread
            )
            results.append((f"Spread ({line_label})", fingerprint, spread))
    return results


def extract_quota_metrics(client: Any) -> tuple[int | None, int | None]:
    """Read quota counters from common ParlayAPI SDK attribute names."""
    quota = getattr(client, "last_quota", None)
    if quota is None:
        return None, None

    def first_number(names: tuple[str, ...]) -> int | None:
        for name in names:
            try:
                candidate = (
                    quota.get(name) if isinstance(quota, dict) else getattr(quota, name, None)
                )
            except Exception:
                continue
            if is_valid_number(candidate):
                return int(round(float(candidate)))
        return None

    used = first_number(
        ("requests_used", "credits_used", "requests_last", "credits_cost", "cost")
    )
    remaining = first_number(
        ("requests_remaining", "credits_remaining", "remaining")
    )
    return used, remaining


def _safe_error(message: Any) -> str:
    text = str(message)
    for secret in (
        os.environ.get("PARLAY_API_KEY", ""),
        os.environ.get("DISCORD_WEBHOOK_URL", ""),
    ):
        if secret:
            text = text.replace(secret, "[redacted]")
    return text[:500]


def _write_scan_run(
    conn: sqlite3.Connection,
    ran_at: datetime,
    sport: str,
    status: str,
    events_found: int,
    arbs_detected: int,
    new_alerts_sent: int,
    credits_used: int | None,
    credits_remaining: int | None,
    error_message: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO scan_runs (
            ran_at, sport, status, events_found, arbs_detected, new_alerts_sent,
            credits_used, credits_remaining, error_message
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            ran_at.isoformat(),
            sport,
            status,
            events_found,
            arbs_detected,
            new_alerts_sent,
            credits_used,
            credits_remaining,
            error_message,
        ),
    )
    conn.commit()


def run_once(
    client: Any,
    conn: sqlite3.Connection,
    webhook_url: str | None = None,
    sports: list[str] = SPORTS,
    books: list[str] = NJ_BOOKS,
    now: datetime | None = None,
    kalshi_client: Any = None,
    budget: Any = None,
) -> list[dict[str, Any]]:
    """`budget` (src.spending.ScanBudget) checks and records every paid request.
    The command-line entry point always supplies one."""
    configured_webhook = (
        os.environ.get("DISCORD_WEBHOOK_URL", "").strip()
        if webhook_url is None
        else webhook_url.strip()
    )
    summaries = []

    for sport in sports:
        ref_now = _as_utc_datetime(now or datetime.now(timezone.utc))
        if ref_now is None:
            raise ValueError("Scan time must be a valid date and time.")
        try:
            request = dict(
                regions="us",
                markets=["h2h", "spreads"],
                bookmakers=books,
                odds_format="american",
            )
            events = (
                budget.parlay_odds(client, sport, **request)
                if budget is not None
                else client.odds(sport, **request)
            )
            if events is None:
                events = []
            if not isinstance(events, (list, tuple)):
                raise TypeError("ParlayAPI odds response was not a list.")
        except Exception as exc:
            credits_used, credits_remaining = extract_quota_metrics(client)
            message = _safe_error(exc)
            _write_scan_run(
                conn,
                ref_now,
                sport,
                "error",
                0,
                0,
                0,
                credits_used,
                credits_remaining,
                message,
            )
            print(f"[ERROR] {sport}: {message}")
            summaries.append({"sport": sport, "status": "error", "error": message})
            if getattr(exc, "budget_blocked", False) or budget is not None and budget.failed:
                break  # Spending is not permitted for the rest of this scan.
            continue

        arbs_detected = 0
        alerts_sent = 0
        errors: list[str] = []

        for event in events:
            if not isinstance(event, dict) or not _event_is_pre_game(event, ref_now):
                continue
            matchup = f"{event.get('away_team', 'Unknown')} @ {event.get('home_team', 'Unknown')}"
            start_time = str(event.get("commence_time", ""))
            try:
                from src.sheet_snapshots import save_snapshot
                save_snapshot(conn, sport, event, books, ref_now)
                opportunities = extract_arbs_from_event(
                    sport, event, books=books, now=ref_now
                )
            except Exception as exc:
                message = _safe_error(exc)
                errors.append(f"event {event.get('id', '[unknown]')}: {message}")
                print(f"[ERROR] {sport} event processing failed: {message}")
                continue

            for market_label, fingerprint, arb in opportunities:
                arb["event_id"] = str(event.get("id", ""))
                arb["source_captured_at"] = ref_now.isoformat()
                arbs_detected += 1
                conn.execute(
                    """
                    INSERT INTO observations (
                        fingerprint, sport, matchup, market_label, start_time,
                        observed_at, payload
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(sport, fingerprint) DO UPDATE SET
                        matchup = excluded.matchup,
                        market_label = excluded.market_label,
                        start_time = excluded.start_time,
                        observed_at = excluded.observed_at,
                        payload = excluded.payload
                    """,
                    (fingerprint, sport, matchup, market_label, start_time,
                     ref_now.isoformat(), json.dumps(arb, allow_nan=False)),
                )
                if not should_send_alert(
                    conn, fingerprint, arb["roi_pct"], now=ref_now
                ):
                    continue
                try:
                    sent = send_discord_alert(
                        configured_webhook,
                        sport,
                        matchup,
                        start_time,
                        market_label,
                        arb,
                    )
                except Exception as exc:
                    sent = False
                    errors.append(f"alert send failed: {_safe_error(exc)}")
                if sent:
                    record_alert(
                        conn,
                        fingerprint,
                        sport,
                        matchup,
                        market_label,
                        arb,
                        now=ref_now,
                    )
                    alerts_sent += 1
                    print(
                        f"[ALERT SENT] {matchup} | {market_label} | "
                        f"+{arb['roi_pct']:.2f}% "
                        f"(${arb['real_profit']:.2f}) [{arb['freshness']}]"
                    )
                elif configured_webhook:
                    errors.append("one or more Discord alerts could not be delivered")

        credits_used, credits_remaining = extract_quota_metrics(client)
        status = "partial" if errors else "ok"
        error_message = "; ".join(errors)[:500] if errors else None
        _write_scan_run(
            conn,
            ref_now,
            sport,
            status,
            len(events),
            arbs_detected,
            alerts_sent,
            credits_used,
            credits_remaining,
            error_message,
        )
        print(
            f"[SCAN] {sport}: {len(events)} events | {arbs_detected} potential "
            f"arbs | {alerts_sent} new alerts | credits used: {credits_used} | "
            f"left: {credits_remaining}"
        )
        summaries.append(
            {
                "sport": sport,
                "status": status,
                "events_found": len(events),
                "arbs_detected": arbs_detected,
                "new_alerts_sent": alerts_sent,
            }
        )
        if kalshi_client is not None:
            from src.kalshi_scan import scan_sport
            scan_sport(kalshi_client, conn, sport, events, books=books, now=ref_now)
    return summaries


def acquire_lock(lock_path: str, stale_file_seconds: int = LOCK_STALE_FILE_SECONDS) -> None:
    # Serialize stale-PID reclamation. Without a stable guard, two starters can
    # both observe a dead PID and one can unlink the other's newly acquired lock.
    lock_file = Path(lock_path).expanduser()
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with open(str(lock_file) + ".guard", "a", encoding="utf-8") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        _acquire_pid_lock(lock_path, stale_file_seconds)


def _acquire_pid_lock(lock_path: str, stale_file_seconds: int) -> None:
    lock_file = Path(lock_path).expanduser()
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY

    for _ in range(2):
        try:
            fd = os.open(str(lock_file), flags, 0o600)
            try:
                os.write(fd, str(os.getpid()).encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            return
        except FileExistsError:
            stale = False
            try:
                contents = lock_file.read_text(encoding="utf-8").strip()
                if contents.isdigit() and int(contents) > 0:
                    try:
                        os.kill(int(contents), 0)
                    except ProcessLookupError:
                        stale = True
                    except PermissionError:
                        stale = False
                    except OSError:
                        stale = False
                else:
                    stale = (
                        time.time() - lock_file.stat().st_mtime
                        >= stale_file_seconds
                    )
            except FileNotFoundError:
                continue
            except OSError:
                stale = False

            if stale:
                try:
                    lock_file.unlink()
                    continue
                except FileNotFoundError:
                    continue
                except OSError:
                    pass
            raise RuntimeError(
                f"Another scanner instance is already running (lock: {lock_file})."
            )
    raise RuntimeError(f"Could not acquire scanner lock: {lock_file}.")


def release_lock(lock_path: str) -> None:
    lock_file = Path(lock_path).expanduser()
    try:
        if lock_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
            lock_file.unlink()
    except (FileNotFoundError, OSError):
        pass


def _create_client(api_key: str) -> Any:
    try:
        from parlay_api import ParlayAPI
    except ImportError as exc:
        raise RuntimeError(
            "ParlayAPI SDK is missing. Install dependencies with "
            "`python -m pip install -r requirements.txt`."
        ) from exc
    return ParlayAPI(api_key=api_key, timeout=30)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="ParlayAPI NJ Arb Scanner 3.1 (observation-only)"
    )
    parser.add_argument(
        "--once", action="store_true", help="Run one scan pass and exit"
    )
    parser.add_argument(
        "--no-alerts", action="store_true",
        help="Save scan results for the dashboard without sending Discord alerts",
    )
    parser.add_argument(
        "--skip-kalshi", action="store_true",
        help="Skip the public Kalshi comparison reads (NBA/NHL game winners only)",
    )
    parser.add_argument(
        "--dashboard-job",
        help=argparse.SUPPRESS,  # Internal: claim a reservation made by the dashboard worker.
    )
    parser.add_argument(
        "--interval-minutes",
        type=int,
        default=20,
        help="Minutes between scans (must be at least 1)",
    )
    args = parser.parse_args()
    if not args.once and args.interval_minutes < 1:
        parser.error("--interval-minutes must be at least 1.")
    if args.dashboard_job and not (args.once and args.no_alerts):
        parser.error("--dashboard-job requires --once --no-alerts.")

    api_key = os.environ.get("PARLAY_API_KEY", "").strip()
    if not api_key:
        raise ValueError("Set PARLAY_API_KEY in your environment first.")

    db_path = runtime_path("ARB_DB_PATH", "arb_scanner.db")
    lock_path = runtime_path("ARB_LOCK_PATH", "arb_scanner.lock")
    acquire_lock(lock_path)
    conn = None
    try:
        conn = init_db(db_path, allow_create=False)
        # Support both `python src/arb_alert_bot.py` and module invocation.
        import sys
        if str(Path(__file__).resolve().parents[1]) not in sys.path:
            sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from src.kalshi import KalshiClient
        kalshi_client = None if args.skip_kalshi else KalshiClient()
        from src.spending import BudgetBlocked, ScanBudget
        client = _create_client(api_key)
        webhook = "" if args.no_alerts else None

        def scan_once() -> bool:
            try:
                if args.dashboard_job:
                    budget = ScanBudget.claim_dashboard(conn, args.dashboard_job)
                else:
                    budget = ScanBudget.admit(conn, "cli" if args.once else "continuous")
            except BudgetBlocked as exc:
                print(f"[BUDGET] Scan not started; no paid request was made. {exc}")
                return False
            try:
                run_once(client, conn, webhook_url=webhook, kalshi_client=kalshi_client, budget=budget)
            finally:
                budget.finish()
            return True

        if args.once:
            if not scan_once():
                raise SystemExit(3)
        else:
            while True:
                scan_once()
                print(f"Sleeping {args.interval_minutes} minutes until next scan...")
                time.sleep(args.interval_minutes * 60)
    finally:
        if conn is not None:
            conn.close()
        release_lock(lock_path)


if __name__ == "__main__":
    main()
