"""SQLite persistence for the validated paper signal lifecycle."""
import json
import sqlite3
from pathlib import Path

from backend.app.strategy.state_machine import SignalLifecycle


class SQLiteSignalLifecycleStore:
    """Atomically persist and restore signal lifecycle snapshots.

    Invalid or tampered snapshots raise on load; they are never silently
    discarded or replaced with an empty registry.
    """

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        if self.database_path != ":memory:":
            Path(self.database_path).expanduser().resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS signal_lifecycle_state (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    ttl_bars INTEGER NOT NULL,
                    payload TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def save(self, lifecycle: SignalLifecycle) -> None:
        """Replace the complete snapshot in one SQLite transaction."""
        if not isinstance(lifecycle, SignalLifecycle):
            raise ValueError("A valid SignalLifecycle is required")
        payload = json.dumps(
            lifecycle.snapshot(), sort_keys=True, separators=(",", ":"),
            allow_nan=False,
        )
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                INSERT INTO signal_lifecycle_state(singleton_id, ttl_bars, payload)
                VALUES (1, ?, ?)
                ON CONFLICT(singleton_id) DO UPDATE SET
                    ttl_bars = excluded.ttl_bars,
                    payload = excluded.payload
                """,
                (lifecycle.ttl_bars, payload),
            )

    def load(self) -> SignalLifecycle:
        """Restore the last committed snapshot, or return a new empty lifecycle."""
        with self._connect() as connection:
            row = connection.execute(
                "SELECT ttl_bars, payload FROM signal_lifecycle_state WHERE singleton_id = 1"
            ).fetchone()
        if row is None:
            return SignalLifecycle()
        ttl_bars, encoded = row
        if isinstance(ttl_bars, bool) or not isinstance(ttl_bars, int) or ttl_bars < 1:
            raise ValueError("Persisted signal lifecycle TTL is invalid")
        try:
            payload = json.loads(encoded)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Persisted signal lifecycle JSON is invalid") from exc
        return SignalLifecycle.restore(payload, ttl_bars=ttl_bars)
