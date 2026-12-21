"""Strict parser for NSE CM UDiFF bhavcopy rows.

The exchange-provided TtlTrfVal field is actual traded value in rupees.
No price-times-volume proxy is calculated here.
"""
from __future__ import annotations

import csv
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from io import StringIO
from math import isfinite
from typing import Iterable


@dataclass(frozen=True, slots=True)
class NSEEquityTurnover:
    symbol: str
    series: str
    trade_date: date
    traded_quantity: int
    traded_value: float


def _number(row: dict[str, str], field: str) -> float:
    raw = row.get(field)
    if raw is None or not str(raw).strip():
        raise ValueError(f"NSE bhavcopy is missing {field}")
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"NSE bhavcopy {field} is malformed") from exc
    if not isfinite(value) or value < 0:
        raise ValueError(f"NSE bhavcopy {field} must be finite and non-negative")
    return value


def _validated_rows(text: str):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("NSE bhavcopy content is empty")
    reader = csv.DictReader(StringIO(text))
    required = {"TradDt", "TckrSymb", "SctySrs", "TtlTradgVol", "TtlTrfVal"}
    headers = {str(item).strip() for item in (reader.fieldnames or [])}
    if not required.issubset(headers):
        raise ValueError("NSE UDiFF bhavcopy is missing required turnover columns")
    for row in reader:
        symbol = str(row.get("TckrSymb") or "").strip().upper()
        series = str(row.get("SctySrs") or "").strip().upper()
        if not symbol or not series:
            raise ValueError("NSE bhavcopy contains a row without symbol or series")
        try:
            trade_date = date.fromisoformat(str(row.get("TradDt") or "").strip())
        except ValueError as exc:
            raise ValueError("NSE bhavcopy trade date is malformed") from exc
        quantity = _number(row, "TtlTradgVol")
        value = _number(row, "TtlTrfVal")
        if not quantity.is_integer():
            raise ValueError("NSE traded quantity must be a whole number")
        if quantity > 0 and value <= 0:
            raise ValueError("NSE traded value must be positive when traded quantity is positive")
        yield NSEEquityTurnover(symbol, series, trade_date, int(quantity), value)


def parse_nse_cm_bhavcopy(text: str, *, symbol: str, series: str = "EQ") -> list[NSEEquityTurnover]:
    """Parse exact UDiFF headers and return chronological rows for one symbol/series."""
    target_symbol = symbol.strip().upper()
    target_series = series.strip().upper()
    if not target_symbol or not target_series:
        raise ValueError("Symbol and series are required")
    rows = []
    seen: set[date] = set()
    for item in _validated_rows(text):
        if item.symbol != target_symbol or item.series != target_series:
            continue
        if item.trade_date in seen:
            raise ValueError(f"Duplicate NSE turnover row for {target_symbol} on {item.trade_date}")
        seen.add(item.trade_date)
        rows.append(item)
    return sorted(rows, key=lambda item: item.trade_date)


def parse_nse_cm_bhavcopy_universe(
    text: str, *, series: str = "EQ"
) -> dict[str, tuple[NSEEquityTurnover, ...]]:
    """Parse one full-market archive once and group validated turnover by symbol."""
    target_series = series.strip().upper()
    if not target_series:
        raise ValueError("Series is required")
    grouped: dict[str, list[NSEEquityTurnover]] = defaultdict(list)
    seen: set[tuple[str, date]] = set()
    for item in _validated_rows(text):
        if item.series != target_series:
            continue
        key = (item.symbol, item.trade_date)
        if key in seen:
            raise ValueError(f"Duplicate NSE turnover row for {item.symbol} on {item.trade_date}")
        seen.add(key)
        grouped[item.symbol].append(item)
    return {
        symbol: tuple(sorted(rows, key=lambda item: item.trade_date))
        for symbol, rows in grouped.items()
    }


def average_actual_turnover(rows: Iterable[NSEEquityTurnover], *, minimum_sessions: int = 10) -> float | None:
    """Mean exchange-reported traded value; returns None until enough sessions exist."""
    if isinstance(minimum_sessions, bool) or not isinstance(minimum_sessions, int) or minimum_sessions < 1:
        raise ValueError("minimum_sessions must be a positive integer")
    values = list(rows)
    if len({item.trade_date for item in values}) != len(values):
        raise ValueError("Turnover input contains duplicate trading dates")
    if len(values) < minimum_sessions:
        return None
    if any(not isfinite(item.traded_value) or item.traded_value < 0 for item in values):
        raise ValueError("Turnover input contains invalid traded value")
    return sum(item.traded_value for item in values) / len(values)
