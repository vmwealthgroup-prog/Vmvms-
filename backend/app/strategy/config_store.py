"""Durable, fail-closed storage for the user's VM-VMS strategy configuration."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from threading import RLock
from contextlib import contextmanager
from typing import Any


class StrategyConfigStore:
    def __init__(self, database_path: str) -> None:
        if not isinstance(database_path, str) or not database_path.strip():
            raise ValueError("database_path is required")
        self.database_path = database_path
        self._lock = RLock()
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS strategy_config (
                    config_id INTEGER PRIMARY KEY CHECK (config_id = 1),
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def get(self) -> dict[str, Any] | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM strategy_config WHERE config_id = 1"
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def save(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Strategy configuration must be an object")
        encoded = json.dumps(payload, sort_keys=True, allow_nan=False)
        with self._lock, self._connect() as connection:
            connection.execute("""
                INSERT INTO strategy_config (config_id, payload, updated_at)
                VALUES (1, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(config_id) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = CURRENT_TIMESTAMP
            """, (encoded,))
        return self.get() or {}
