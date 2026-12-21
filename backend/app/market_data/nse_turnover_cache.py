"""Small bounded in-memory cache for validated NSE turnover responses."""
from __future__ import annotations

from collections import OrderedDict
from datetime import date
from threading import RLock
from time import monotonic

from backend.app.market_data.nse_bhavcopy import NSEEquityTurnover


class NSETurnoverCache:
    """TTL/LRU cache; only validated exchange-reported rows are stored."""

    def __init__(self, *, max_entries: int = 256, ttl_seconds: float = 21600.0):
        if isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries < 1:
            raise ValueError("max_entries must be a positive integer")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.max_entries = max_entries
        self.ttl_seconds = float(ttl_seconds)
        self._items: OrderedDict[tuple[str, str, date, date], tuple[float, tuple[NSEEquityTurnover, ...]]] = OrderedDict()
        self._lock = RLock()

    def get(
        self, symbol: str, series: str, from_date: date, to_date: date
    ) -> tuple[NSEEquityTurnover, ...] | None:
        key = (symbol.strip().upper(), series.strip().upper(), from_date, to_date)
        now = monotonic()
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires_at, rows = item
            if expires_at <= now:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return rows

    def put(
        self, symbol: str, series: str, from_date: date, to_date: date,
        rows: list[NSEEquityTurnover] | tuple[NSEEquityTurnover, ...],
    ) -> None:
        key = (symbol.strip().upper(), series.strip().upper(), from_date, to_date)
        frozen_rows = tuple(rows)
        with self._lock:
            self._items[key] = (monotonic() + self.ttl_seconds, frozen_rows)
            self._items.move_to_end(key)
            while len(self._items) > self.max_entries:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
