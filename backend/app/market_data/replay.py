"""Offline CSV ingestion and deterministic completed-candle replay.

No network, broker, order-routing, or live execution functionality is present.
"""
import csv
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from backend.app.market_data.models import Candle, validate_candle_batch


@dataclass(frozen=True, slots=True)
class ReplayStep:
    """A point-in-time view containing no candles later than the current one."""

    index: int
    candle: Candle
    history: tuple[Candle, ...]


def _parse_bool(value: str, *, row_number: int) -> bool:
    normalized = value.strip().lower()
    if normalized in {"true", "1", "yes"}:
        return True
    if normalized in {"false", "0", "no"}:
        return False
    raise ValueError(f"CSV row {row_number}: complete must be true/false")


def load_candle_csv(path: str | Path) -> list[Candle]:
    """Load a single-symbol, chronological CSV of completed 5-minute candles.

    Required columns: symbol,timestamp,open,high,low,close,volume.
    Optional columns: timeframe,complete. Timestamps must include a UTC offset.
    """
    required = {"symbol", "timestamp", "open", "high", "low", "close", "volume"}
    candles: list[Candle] = []
    with Path(path).open("r", newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        headers = {name.strip().lower() for name in (reader.fieldnames or [])}
        missing = required - headers
        if missing:
            raise ValueError(f"CSV missing required columns: {', '.join(sorted(missing))}")

        for row_number, raw in enumerate(reader, start=2):
            row = {(key or "").strip().lower(): (value or "").strip()
                   for key, value in raw.items()}
            try:
                timestamp = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00"))
                candle = Candle(
                    symbol=row["symbol"],
                    timestamp=timestamp,
                    open=float(row["open"]),
                    high=float(row["high"]),
                    low=float(row["low"]),
                    close=float(row["close"]),
                    volume=float(row["volume"]),
                    timeframe=row.get("timeframe") or "5m",
                    complete=_parse_bool(row.get("complete") or "true", row_number=row_number),
                )
                if timestamp.minute % 5 != 0 or timestamp.second or timestamp.microsecond:
                    raise ValueError("timestamp is not aligned to a 5-minute boundary")
                candles.append(candle)
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"CSV row {row_number}: {exc}") from exc

    if not candles:
        raise ValueError("CSV contains no candle rows")
    if len({c.symbol for c in candles}) != 1:
        raise ValueError("CSV replay file must contain exactly one symbol")
    validate_candle_batch(candles)
    return candles


def replay_completed_candles(candles: Sequence[Candle]) -> Iterator[ReplayStep]:
    """Yield chronological prefixes; each step sees current and past candles only."""
    validate_candle_batch(list(candles))
    if len({c.symbol for c in candles}) != 1:
        raise ValueError("Replay accepts exactly one symbol per stream")
    history: list[Candle] = []
    for index, candle in enumerate(candles):
        history.append(candle)
        yield ReplayStep(index=index, candle=candle, history=tuple(history))
