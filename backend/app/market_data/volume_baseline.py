"""Session-aware relative-volume baseline for completed NSE 5-minute candles.

RVOL compares the latest completed bar with the same time-of-day bar on
prior sessions. Missing bars are never synthesized and insufficient history
returns an unavailable result rather than a guessed value.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from zoneinfo import ZoneInfo

from backend.app.market_data.models import Candle, validate_candle_batch

IST = ZoneInfo("Asia/Kolkata")
DEFAULT_LOOKBACK_SESSIONS = 20
DEFAULT_MINIMUM_SESSIONS = 10


@dataclass(frozen=True, slots=True)
class RelativeVolumeResult:
    symbol: str
    observed_at: datetime
    rvol: float
    current_volume: float
    baseline_average_volume: float
    sessions_used: int


def calculate_relative_volume(
    candles: list[Candle] | tuple[Candle, ...],
    *,
    lookback_sessions: int = DEFAULT_LOOKBACK_SESSIONS,
    minimum_sessions: int = DEFAULT_MINIMUM_SESSIONS,
) -> RelativeVolumeResult | None:
    """Calculate latest-bar RVOL against matching 5m slots from prior sessions.

    The input must be chronological completed candles for one symbol. The
    latest candle is the observation; only distinct earlier local session
    dates with the identical 5-minute start time contribute to its baseline.
    """
    if (
        isinstance(lookback_sessions, bool)
        or not isinstance(lookback_sessions, int)
        or not 1 <= lookback_sessions <= 60
    ):
        raise ValueError("lookback_sessions must be an integer from 1 to 60")
    if (
        isinstance(minimum_sessions, bool)
        or not isinstance(minimum_sessions, int)
        or not 1 <= minimum_sessions <= lookback_sessions
    ):
        raise ValueError("minimum_sessions must be between 1 and lookback_sessions")
    if not isinstance(candles, (list, tuple)) or not candles:
        return None
    validate_candle_batch(list(candles))
    symbols = {item.symbol for item in candles}
    if len(symbols) != 1:
        raise ValueError("RVOL input must contain one symbol")
    current = candles[-1]
    current_local = current.timestamp.astimezone(IST)
    current_slot = current_local.time()
    current_date = current_local.date()

    prior_by_date: dict[object, float] = {}
    for candle in reversed(candles[:-1]):
        local = candle.timestamp.astimezone(IST)
        session_date = local.date()
        if session_date >= current_date or local.time() != current_slot:
            continue
        if session_date not in prior_by_date:
            prior_by_date[session_date] = float(candle.volume)
        if len(prior_by_date) >= lookback_sessions:
            break

    volumes = list(prior_by_date.values())
    if len(volumes) < minimum_sessions:
        return None
    baseline = sum(volumes) / len(volumes)
    if not isfinite(baseline) or baseline <= 0:
        return None
    rvol = float(current.volume) / baseline
    if not isfinite(rvol):
        return None
    return RelativeVolumeResult(
        symbol=current.symbol,
        observed_at=current.timestamp,
        rvol=rvol,
        current_volume=float(current.volume),
        baseline_average_volume=baseline,
        sessions_used=len(volumes),
    )
