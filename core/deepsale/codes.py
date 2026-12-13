"""Workspace-local, immutable lead numbers issued inside a write transaction."""

from __future__ import annotations

FORMAT = "DS-%06d"


def issue(connection) -> str:
    """Take the next number from this workspace's counter (caller owns the transaction)."""
    row = connection.execute("SELECT next_value FROM code_counter WHERE id = 1").fetchone()
    if row is None:
        raise RuntimeError("code counter is missing")
    value = int(row[0])
    connection.execute("UPDATE code_counter SET next_value = ? WHERE id = 1", (value + 1,))
    return FORMAT % value
