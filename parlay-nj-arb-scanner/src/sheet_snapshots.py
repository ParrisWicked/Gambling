"""Persist only relevant public game quotes, independently from arb detection."""

import json


def migrate_table(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS event_snapshots(
            id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT NOT NULL,
            sport TEXT NOT NULL, captured_at TEXT NOT NULL, payload TEXT NOT NULL,
            UNIQUE(sport,event_id,captured_at)
        )
    """)


def save_snapshot(conn, sport, event, books, captured):
    event_id = str(event.get("id", "")).strip()
    if not event_id:
        return
    clean = {key: event.get(key) for key in
             ("id", "home_team", "away_team", "commence_time", "last_update")}
    clean["bookmakers"] = []
    for book in event.get("bookmakers", []) or []:
        if not isinstance(book, dict) or book.get("key") not in books:
            continue
        markets = []
        for market in book.get("markets", []) or []:
            if not isinstance(market, dict) or market.get("key") not in ("h2h", "spreads"):
                continue
            outcomes = [
                {key: out.get(key) for key in ("name", "price", "point", "last_update")}
                for out in market.get("outcomes", []) or [] if isinstance(out, dict)
            ]
            markets.append({"key": market["key"], "last_update": market.get("last_update"),
                            "outcomes": outcomes})
        clean["bookmakers"].append({"key": book["key"], "markets": markets})
    conn.execute(
        """INSERT INTO event_snapshots(event_id,sport,captured_at,payload) VALUES(?,?,?,?)
        ON CONFLICT(sport,event_id,captured_at) DO UPDATE SET payload=excluded.payload""",
        (event_id, sport, captured.isoformat(), json.dumps(clean, allow_nan=False)),
    )
