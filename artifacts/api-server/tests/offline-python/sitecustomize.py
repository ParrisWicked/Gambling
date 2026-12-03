"""Disable all Python outbound sockets during offline end-to-end tests."""
import socket
import os
from pathlib import Path


def blocked(*args, **kwargs):
    raise RuntimeError("Network disabled by offline scanner test fixture")


socket.socket.connect = blocked
socket.socket.connect_ex = blocked
socket.create_connection = blocked

# Lets the test driver verify the actual API subprocess inherited the offline
# fixture before it submits a scan. Never loaded by normal app operation.
database = os.environ.get("ARB_DB_PATH", "")
if database.startswith("/tmp/parlay-manual-e2e."):
    Path(database).parent.joinpath("offline-network-blocked").write_text("active", encoding="utf-8")
