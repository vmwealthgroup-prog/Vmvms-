"""Read-only Kotak SFeed tick normalization and completed 5-minute candle aggregation."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo
from backend.app.market_data.models import Candle, validate_candle_batch

IST = ZoneInfo("Asia/Kolkata")
SESSION_OPEN = time(9, 15)
SESSION_CLOSE = time(15, 30)
BAR_MINUTES = 5

@dataclass(frozen=True, slots=True)
class NormalizedTick:
    symbol: str
    exchange_segment: str
    instrument_token: str
    timestamp: datetime
    price: float
    cumulative_volume: float

def _as_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        stamp = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        if value <= 0 or not isfinite(float(value)):
            raise ValueError("SFeed tick timestamp is missing or invalid")
        try:
            numeric = float(value)
            if not isfinite(numeric) or numeric <= 0:
                raise ValueError("SFeed tick timestamp is missing or invalid")
            seconds = numeric / 1000 if numeric > 10_000_000_000 else numeric
            stamp = datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OverflowError, OSError) as exc:
            raise ValueError("SFeed tick timestamp is outside the supported range") from exc
    elif isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("Unsupported SFeed tick timestamp") from exc
    else:
        raise ValueError("Unsupported SFeed tick timestamp type")
    if stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError("SFeed tick timestamp must be timezone-aware")
    return stamp.astimezone(IST)

def normalize_sfeed_tick(message: Any) -> NormalizedTick:
    segment = str(getattr(message, "exchange_segment", "") or "").strip()
    token = str(getattr(message, "instrument_token", "") or "").strip()
    symbol = str(getattr(message, "trading_symbol", None) or "").strip()
    if segment not in {"nse_cm", "nse_fo"} or not token:
        raise ValueError("Unsupported or unresolved SFeed instrument identity")
    raw_time = getattr(message, "last_update_time", None) or getattr(message, "last_trade_time", None)
    stamp = _as_datetime(raw_time)
    try:
        price = float(getattr(message, "last_traded_price", 0) or 0)
        volume = float(getattr(message, "volume_traded_today", 0) or 0)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("SFeed price or cumulative volume is malformed") from exc
    if not isfinite(price) or price <= 0:
        raise ValueError("SFeed LTP must be finite and positive")
    if not isfinite(volume) or volume < 0:
        raise ValueError("SFeed cumulative volume must be finite and non-negative")
    return NormalizedTick(symbol or f"{segment}:{token}", segment, token, stamp, price, volume)

@dataclass(slots=True)
class _BuildingBar:
    symbol: str
    start: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float

class FiveMinuteCandleAggregator:
    """Session-aligned bars; only a later bucket can complete the active candle."""
    def __init__(self) -> None:
        self._bars: dict[str, _BuildingBar] = {}
        self._last_tick: dict[str, datetime] = {}
        self._last_cumulative: dict[str, float] = {}
        self._session_date: dict[str, date] = {}

    @staticmethod
    def _bucket(timestamp: datetime) -> datetime:
        local = timestamp.astimezone(IST)
        if not (SESSION_OPEN <= local.time() < SESSION_CLOSE):
            raise ValueError("Tick is outside the NSE regular market session")
        opened = datetime.combine(local.date(), SESSION_OPEN, tzinfo=IST)
        elapsed = int((local - opened).total_seconds() // (BAR_MINUTES * 60))
        return opened + timedelta(minutes=BAR_MINUTES * elapsed)

    def push(self, tick: NormalizedTick) -> list[Candle]:
        local = tick.timestamp.astimezone(IST)
        symbol = tick.symbol
        key = f"{tick.exchange_segment}:{tick.instrument_token}"
        prior_tick = self._last_tick.get(key)
        if prior_tick is not None and local <= prior_tick:
            return []
        bucket = self._bucket(local)
        if self._session_date.get(key) != local.date():
            self._bars.pop(key, None)
            self._last_cumulative.pop(key, None)
            self._session_date[key] = local.date()
        prior_volume = self._last_cumulative.get(key)
        delta = 0.0 if prior_volume is None or tick.cumulative_volume < prior_volume else tick.cumulative_volume - prior_volume
        self._last_cumulative[key] = tick.cumulative_volume
        self._last_tick[key] = local
        current = self._bars.get(key)
        emitted: list[Candle] = []
        if current is not None and bucket > current.start:
            candle = Candle(current.symbol, current.start, current.open, current.high,
                            current.low, current.close, current.volume, "5m", True)
            validate_candle_batch([candle])
            emitted.append(candle)
            current = None
        elif current is not None and bucket < current.start:
            return []
        if current is None:
            self._bars[key] = _BuildingBar(symbol, bucket, tick.price, tick.price,
                                               tick.price, tick.price, delta)
        else:
            current.high = max(current.high, tick.price)
            current.low = min(current.low, tick.price)
            current.close = tick.price
            current.volume += delta
        return emitted

    def flush(self) -> None:
        """Discard the active partial candle; never publish it as complete."""
        self._bars.clear()
        self._last_tick.clear()
        self._last_cumulative.clear()
        self._session_date.clear()
