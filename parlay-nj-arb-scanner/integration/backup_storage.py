"""Real cloud byte transport with synthetic SQLite only. Use the pnpm launcher."""

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch


def require(condition):
    # Do not expose paths, provider output, receipts or database contents.
    if not condition:
        raise RuntimeError("Synthetic backup integration assertion failed.")


def passed(label):
    print("PASS " + label, flush=True)


def main():
    require(os.environ.get("ARB_BACKUP_STORAGE_INTEGRATION") == "1")
    require(re.search(r"/backup-storage-integration/[a-f0-9]{32}$",
                      os.environ.get("PRIVATE_OBJECT_DIR", "")))
    require(len(sys.argv) == 2)
    root = Path(sys.argv[1]).resolve()
    database = root / "source.sqlite3"
    require(root.is_dir() and not any(root.iterdir()))
    require(os.environ.get("ARB_DB_PATH") == str(database))
    require(Path(os.environ["ARB_BACKUP_TRANSPORT"]).is_file())

    # Python can only use offline SQLite. Real cloud I/O happens exclusively in
    # the production Node child transport, whose captured errors are sanitized.
    with patch("socket.socket.connect", side_effect=RuntimeError("Python network forbidden")), \
         patch("socket.create_connection", side_effect=RuntimeError("Python network forbidden")):
        from src.arb_alert_bot import init_db
        from src import store_backup_remote as remote
        from src.store_backup import inspect_backup

        with patch("src.store_backup.restore", side_effect=RuntimeError("Restore forbidden")), \
             patch.object(remote, "schedule", side_effect=RuntimeError("Scheduler forbidden")):
            connection = init_db(database)
            try:
                connection.execute("PRAGMA journal_mode=WAL")
                connection.execute(
                    "INSERT INTO scan_runs(ran_at,sport,credits_remaining) VALUES (?,?,?)",
                    ("synthetic-storage-check", "synthetic-only", 123))
                # Include committed WAL content and an additive table/BLOB in
                # the inventory rather than testing an empty initialized store.
                connection.execute("CREATE TABLE integration_fixture(id INTEGER PRIMARY KEY, data BLOB)")
                connection.execute("INSERT INTO integration_fixture VALUES (?,?)", (1, b"synthetic\x00data"))
                connection.commit()
                require(connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal")
                before = connection.execute("SELECT * FROM scan_runs").fetchall()
                passed("synthetic wal store initialized with python networking blocked")
                require(json.loads(remote.transport("list")) == [])
                passed("isolated private prefix starts empty")

                receipt = remote.run_once(database)
                name = receipt["object"]
                require(json.loads(remote.transport("list")) == [name + ".verified.json"])
                passed("real crc32c upload readback and receipt listing")

                target = root / "offline.sqlite3"
                require(remote.download_verified(name, target) == receipt)
                require(remote.fingerprint(target) == receipt["sha256"])
                require(target.stat().st_size == receipt["bytes"])
                require(inspect_backup(target) == receipt["snapshot"])
                require(target.stat().st_mode & 0o777 == 0o600)
                with sqlite3.connect(target.as_uri() + "?mode=ro", uri=True) as offline:
                    require(offline.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
                    require(offline.execute("SELECT * FROM scan_runs").fetchall() == before)
                    require(offline.execute("SELECT data FROM integration_fixture").fetchone()[0] == b"synthetic\x00data")
                passed("sha256 size manifest and offline sqlite integrity")

                # A different payload must get the provider's real precondition
                # failure for BOTH object types, not just any transport error.
                replacement = root / "replacement"
                replacement.write_bytes(b"must never replace a generation")
                for key in (name, name + ".verified.json"):
                    result = subprocess.run(
                        ["node", os.environ["ARB_BACKUP_TRANSPORT"], "upload", key, str(replacement)],
                        capture_output=True, timeout=180, check=False)
                    require(result.returncode != 0)
                    require(b"failed (412)" in result.stderr)
                    require(result.stdout == b"")
                unchanged = root / "unchanged.sqlite3"
                require(remote.download_verified(name, unchanged) == receipt)
                require(remote.fingerprint(unchanged) == receipt["sha256"])
                passed("create only rejects snapshot and receipt overwrite")

                # Real downloads followed by deliberate LOCAL receipt damage
                # must never publish a destination. No corrupt cloud writes.
                def wrong_digest(action, key=None, local=None):
                    value = remote.transport(action, key, local)
                    if action == "download" and key.endswith(".verified.json"):
                        data = json.loads(Path(local).read_text())
                        data["sha256"] = "0" * 64
                        Path(local).write_text(json.dumps(data))
                    return value

                rejected = root / "must-not-publish.sqlite3"
                try:
                    remote.download_verified(name, rejected, wrong_digest)
                except RuntimeError:
                    pass
                else:
                    raise RuntimeError("Digest mismatch was accepted.")
                require(not rejected.exists())
                with sqlite3.connect(unchanged) as damaged:
                    damaged.execute("UPDATE integration_fixture SET data=?", (b"changed",))
                try:
                    inspect_backup(unchanged)
                except RuntimeError:
                    pass
                else:
                    raise RuntimeError("Changed SQLite inventory was accepted.")
                passed("digest and sqlite tampering fail closed")

                require(connection.execute("SELECT * FROM scan_runs").fetchall() == before)
                require(connection.execute("SELECT COUNT(*) FROM dashboard_scan_jobs").fetchone()[0] == 0)
                require(not list((root / "backups").glob(".upload-*")))
                require(json.loads(remote.transport("list")) == [name + ".verified.json"])
                passed("synthetic source unchanged and no scan jobs created")
            finally:
                connection.close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit("Synthetic storage integration failed; no provider details are logged.")
