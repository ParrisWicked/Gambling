"""Private subprocess transport. stdin carries financial data, never argv."""

import argparse
import json
import sqlite3
import sys

from .arb_alert_bot import init_db, runtime_path
from .ledger import command, get_snapshot
from .ledger_import_export import report
from .store import connect_store, validate_store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("snapshot", "command", "report"))
    parser.add_argument("--actor", default="")
    args = parser.parse_args()
    conn = None
    try:
        path = runtime_path("ARB_DB_PATH", "arb_scanner.db")
        if args.action == "command":
            conn = init_db(path, allow_create=False)
            raw = sys.stdin.read(100001)
            if len(raw.encode()) > 100000:
                raise ValueError("Ledger request exceeds 100KB.")
            value = command(conn, json.loads(raw), args.actor)
            result = {"result": value}
        else:
            # Strictly read-only: the explicit migration command upgrades stores.
            conn = connect_store(path, readonly=True)
            validate_store(conn)
            if args.action == "report":
                d = json.loads(sys.stdin.read(1000))
                result = report(conn, d.get("year"), d.get("timezone"))
            else:
                result = get_snapshot(conn)
        print(json.dumps(result, ensure_ascii=True, allow_nan=False))
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        # Only intentional bounded validation errors; no provider/storage output.
        message = str(exc) if isinstance(exc, ValueError) else "Invalid ledger command fields."
        print(json.dumps({"error": message[:500]}))
        return 2
    except (sqlite3.Error, RuntimeError, OSError):
        print(json.dumps({"error": "Ledger store unavailable. Verify the store and run the offline migration; no scan or trade was attempted."}))
        return 1
    finally:
        if conn is not None:
            conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
