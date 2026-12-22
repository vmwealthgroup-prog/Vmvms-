"""Small bounded cache for validated NSE turnover responses."""
from __future__ import annotations

from collections import OrderedDict
from datetime import date
from math import isfinite
from threading import RLock
from time import monotonic

from backend.app.market_data.nse_bhavcopy import NSEEquityTurnover


class NSETurnoverCache:
    """TTL/LRU cache; only validated exchange-reported rows are stored."""

    def __init__(self, *, max_entries: int = 256, ttl_seconds: float = 21600.0):
        if isinstance(max_entries, bool) or not isinstance(max_entries, int) or max_entries < 1:
            raise ValueError("max_entries must be a positive integer")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) or not isfinite(ttl_seconds) or ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be a finite positive number")
        self.max_entries = max_entries
        self.ttl_seconds = float(ttl_seconds)
        self._items: OrderedDict[
            tuple[str, str, date, date],
            tuple[float, tuple[NSEEquityTurnover, ...]],
        ] = OrderedDict()
        self._lock = RLock()

    @staticmethod
    def _key(symbol: str, series: str, from_date: date, to_date: date):
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("symbol must be a non-empty string")
        if not isinstance(series, str) or not series.strip():
            raise ValueError("series must be a non-empty string")
        if type(from_date) is not date or type(to_date) is not date:
            raise ValueError("cache dates must be date values")
        if to_date < from_date:
            raise ValueError("to_date must be on or after from_date")
        return symbol.strip().upper(), series.strip().upper(), from_date, to_date

    def get(
        self, symbol: str, series: str, from_date: date, to_date: date
    ) -> tuple[NSEEquityTurnover, ...] | None:
        key = self._key(symbol, series, from_date, to_date)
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
        key = self._key(symbol, series, from_date, to_date)
        if not isinstance(rows, (list, tuple)):
            raise ValueError("cache rows must be a list or tuple")
        frozen_rows = tuple(rows)
        seen: set[date] = set()
        for row in frozen_rows:
            if not isinstance(row, NSEEquityTurnover):
                raise ValueError("cache contains an invalid turnover row")
            if row.symbol.strip().upper() != key[0] or row.series.strip().upper() != key[1]:
                raise ValueError("cache row identity does not match its key")
            if type(row.trade_date) is not date or not from_date <= row.trade_date <= to_date:
                raise ValueError("cache row date is outside the requested range")
            if row.trade_date in seen:
                raise ValueError("cache contains duplicate trading dates")
            if isinstance(row.traded_quantity, bool) or not isinstance(row.traded_quantity, int) or row.traded_quantity < 0:
                raise ValueError("cache row quantity is invalid")
            if isinstance(row.traded_value, bool) or not isinstance(row.traded_value, (int, float)) or not isfinite(row.traded_value) or row.traded_value < 0:
                raise ValueError("cache row traded value is invalid")
            if row.traded_quantity > 0 and row.traded_value <= 0:
                raise ValueError("cache row traded value must be positive for positive quantity")
            seen.add(row.trade_date)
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
