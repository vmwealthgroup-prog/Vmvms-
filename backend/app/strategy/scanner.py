"""Deterministic cash and index-option candidate scanners.

Scanners rank completed 5-minute setups and explain hard-gate rejections.
They never create signals, orders, fills, or broker requests.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from math import isfinite
from typing import Mapping, Sequence

from backend.app.indicators.core import calculate_snapshot
from backend.app.market_data.instruments import (
    Instrument, OptionRight, OptionContract, resolve_index_option,
)
from backend.app.market_data.models import Candle, validate_candle_batch


@dataclass(frozen=True, slots=True)
class ScannerConfig:
    min_price: float = 50.0
    max_price: float = 2000.0
    min_daily_move_pct: float = 3.0
    min_rvol: float = 2.0
    preferred_rvol: float = 3.0
    max_spread_pct: float = 0.50
    preferred_spread_pct: float = 0.15
    min_average_turnover: float = 5_000_000.0
    minimum_score: int = 70


def _validate_config(config: ScannerConfig) -> None:
    if not isinstance(config, ScannerConfig):
        raise ValueError("config must be a ScannerConfig")
    numeric_fields = (
        ("min_price", config.min_price), ("max_price", config.max_price),
        ("min_daily_move_pct", config.min_daily_move_pct),
        ("min_rvol", config.min_rvol), ("preferred_rvol", config.preferred_rvol),
        ("max_spread_pct", config.max_spread_pct),
        ("preferred_spread_pct", config.preferred_spread_pct),
        ("min_average_turnover", config.min_average_turnover),
    )
    for name, value in numeric_fields:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
            raise ValueError(f"{name} must be a finite number")
    if config.min_price <= 0 or config.max_price < config.min_price:
        raise ValueError("price range must be positive and max_price >= min_price")
    if config.min_daily_move_pct < 0 or config.min_rvol < 0:
        raise ValueError("daily-move and RVOL thresholds must be non-negative")
    if config.preferred_rvol < config.min_rvol:
        raise ValueError("preferred_rvol must be >= min_rvol")
    if config.max_spread_pct < 0 or not 0 <= config.preferred_spread_pct <= config.max_spread_pct:
        raise ValueError("spread thresholds must satisfy 0 <= preferred <= maximum")
    if config.min_average_turnover < 0:
        raise ValueError("min_average_turnover must be non-negative")
    if isinstance(config.minimum_score, bool) or not isinstance(config.minimum_score, int) or not 0 <= config.minimum_score <= 100:
        raise ValueError("minimum_score must be an integer from 0 to 100")


@dataclass(frozen=True, slots=True)
class ScanCandidate:
    symbol: str
    category: str
    direction: str | None
    score: int
    eligible: bool
    last_price: float
    daily_move_pct: float
    rvol: float
    spread_pct: float
    reasons: tuple[str, ...]
    rejections: tuple[str, ...]
    contract: OptionContract | None = None


def _quality_score(rvol: float, daily_move: float, aligned: bool,
                   pullback: bool, spread: float, turnover: float,
                   config: ScannerConfig) -> int:
    score = 0
    score += 25 if rvol >= config.preferred_rvol else 20 if rvol >= config.min_rvol else 0
    score += 20 if abs(daily_move) >= config.min_daily_move_pct else 0
    score += 20 if aligned else 0
    score += 20 if pullback else 0
    score += 15 if spread <= config.preferred_spread_pct and turnover >= config.min_average_turnover * 2 else (
        10 if spread <= config.max_spread_pct and turnover >= config.min_average_turnover else 0
    )
    return score


def _validate_inputs(rvol: float, spread_pct: float, turnover: float) -> None:
    for value, name in ((rvol, "rvol"), (spread_pct, "spread_pct"), (turnover, "average_turnover")):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value < 0:
            raise ValueError(f"{name} must be finite and non-negative")


def _direction_and_structure(candles: Sequence[Candle], rvol: float,
                             config: ScannerConfig) -> tuple[str | None, bool, bool, float]:
    snapshot = calculate_snapshot(candles)
    latest, impulse, pullback = candles[-1], candles[-4], candles[-3]
    direction = None
    if snapshot.close > snapshot.vwap and snapshot.close > snapshot.ema200 and snapshot.ema9 > snapshot.ema20:
        direction = "LONG"
    elif snapshot.close < snapshot.vwap and snapshot.close < snapshot.ema200 and snapshot.ema9 < snapshot.ema20:
        direction = "SHORT"
    if direction == "LONG":
        pullback_ok = pullback.low <= max(snapshot.ema9, snapshot.vwap) + 0.25 * snapshot.atr14
        confirmation = latest.close > latest.open and latest.close > candles[-2].high
    elif direction == "SHORT":
        pullback_ok = pullback.high >= min(snapshot.ema9, snapshot.vwap) - 0.25 * snapshot.atr14
        confirmation = latest.close < latest.open and latest.close < candles[-2].low
    else:
        pullback_ok = confirmation = False
    contracting = pullback.volume < impulse.volume
    expanding = latest.volume > pullback.volume
    return direction, bool(pullback_ok and contracting), bool(confirmation and expanding), snapshot.close


def scan_cash_candidate(
    symbol: str, candles: Sequence[Candle], *, daily_move_pct: float,
    rvol: float, spread_pct: float, average_turnover: float,
    config: ScannerConfig = ScannerConfig(),
) -> ScanCandidate:
    """Evaluate one NSE cash symbol using completed 5m candles and quote-quality inputs."""
    _validate_config(config)
    if not isinstance(symbol, str) or not symbol.strip() or not candles:
        raise ValueError("A symbol and completed candle history are required")
    validate_candle_batch(list(candles))
    if len({c.symbol for c in candles}) != 1 or candles[-1].symbol != symbol:
        raise ValueError("Cash scanner requires one matching symbol")
    _validate_inputs(rvol, spread_pct, average_turnover)
    if isinstance(daily_move_pct, bool) or not isinstance(daily_move_pct, (int, float)) or not isfinite(daily_move_pct):
        raise ValueError("daily_move_pct must be finite")
    if len(candles) < 201:
        raise ValueError("At least 201 completed 5m candles are required")
    direction, pullback, confirmation, price = _direction_and_structure(candles, rvol, config)
    reasons = (
        "VWAP and EMA9/EMA20/EMA200 direction aligned" if direction else "",
        "First pullback volume contracted" if pullback else "",
        "Latest completed candle confirms breakout/breakdown" if confirmation else "",
        "Relative volume meets threshold" if rvol >= config.min_rvol else "",
        "Spread and average turnover meet liquidity threshold"
        if spread_pct <= config.max_spread_pct and average_turnover >= config.min_average_turnover else "",
    )
    rejections = []
    if not config.min_price <= price <= config.max_price:
        rejections.append("Price outside configured cash range")
    if abs(daily_move_pct) < config.min_daily_move_pct:
        rejections.append("Absolute daily move below minimum")
    if rvol < config.min_rvol:
        rejections.append("Relative volume below minimum")
    if spread_pct > config.max_spread_pct:
        rejections.append("Bid/ask spread exceeds maximum")
    if average_turnover < config.min_average_turnover:
        rejections.append("Average traded value below liquidity minimum")
    if direction is None:
        rejections.append("VWAP/EMA trend alignment absent")
    if not pullback:
        rejections.append("No qualifying first pullback with volume contraction")
    if not confirmation:
        rejections.append("No completed 5m breakout/breakdown confirmation")
    score = _quality_score(rvol, daily_move_pct, direction is not None,
                           pullback and confirmation, spread_pct,
                           average_turnover, config)
    if score < config.minimum_score:
        rejections.append("Composite score below minimum")
    return ScanCandidate(
        symbol=symbol, category="CASH", direction=direction, score=score,
        eligible=not rejections, last_price=price, daily_move_pct=daily_move_pct,
        rvol=rvol, spread_pct=spread_pct,
        reasons=tuple(item for item in reasons if item),
        rejections=tuple(rejections),
    )


def scan_cash_universe(
    histories: Mapping[str, Sequence[Candle]],
    quality: Mapping[str, Mapping[str, float]],
    *, config: ScannerConfig = ScannerConfig(),
) -> list[ScanCandidate]:
    """Scan a cash universe; missing quote-quality inputs fail closed per symbol."""
    results = []
    for symbol in sorted(histories):
        values = quality.get(symbol, {})
        try:
            candidate = scan_cash_candidate(
                symbol, histories[symbol],
                daily_move_pct=values["daily_move_pct"],
                rvol=values["rvol"], spread_pct=values["spread_pct"],
                average_turnover=values["average_turnover"], config=config,
            )
        except (KeyError, TypeError, ValueError) as exc:
            history = histories.get(symbol, ())
            last_price = (
                history[-1].close
                if isinstance(history, Sequence) and history
                and isinstance(history[-1], Candle)
                else 0.0
            )
            results.append(ScanCandidate(
                symbol=symbol, category="CASH", direction=None, score=0,
                eligible=False, last_price=last_price,
                daily_move_pct=0, rvol=0, spread_pct=0, reasons=(),
                rejections=(f"Input/data validation failed: {exc}",),
            ))
            continue
        results.append(candidate)
    return sorted(results, key=lambda item: (item.eligible, item.score, item.symbol), reverse=True)


def scan_index_option_candidate(
    instruments: Sequence[Instrument], *, underlying: str,
    underlying_candles: Sequence[Candle], spot_price: float, as_of: date,
    option_rvol: float, option_spread_pct: float, option_average_turnover: float,
    right: OptionRight | None = None, config: ScannerConfig = ScannerConfig(),
) -> ScanCandidate:
    """Choose a current option contract only after underlying and option-liquidity gates."""
    _validate_config(config)
    if len(underlying_candles) < 201:
        raise ValueError("At least 201 completed underlying 5m candles are required")
    validate_candle_batch(list(underlying_candles))
    _validate_inputs(option_rvol, option_spread_pct, option_average_turnover)
    direction, pullback, confirmation, _ = _direction_and_structure(
        underlying_candles, option_rvol, config
    )
    selected_right = right or (OptionRight.CE if direction == "LONG" else OptionRight.PE)
    if direction is None:
        raise ValueError("Underlying has no aligned VWAP/EMA direction")
    if (direction == "LONG" and selected_right is not OptionRight.CE) or (
        direction == "SHORT" and selected_right is not OptionRight.PE
    ):
        raise ValueError("Option right conflicts with underlying trend direction")
    contract = resolve_index_option(
        instruments, underlying=underlying, spot_price=spot_price,
        right=selected_right, as_of=as_of, exclude_expiry_day=True,
    )
    reasons = []
    rejections = []
    if option_rvol >= config.min_rvol:
        reasons.append("Option relative volume meets threshold")
    else:
        rejections.append("Option relative volume below minimum")
    if option_spread_pct <= config.max_spread_pct and option_average_turnover >= config.min_average_turnover:
        reasons.append("Option spread and turnover meet liquidity threshold")
    else:
        rejections.append("Option spread or traded value fails liquidity threshold")
    if not pullback:
        rejections.append("Underlying first-pullback structure not confirmed")
    else:
        reasons.append("Underlying first pullback with volume contraction")
    if not confirmation:
        rejections.append("Underlying has no completed 5m confirmation")
    else:
        reasons.append("Underlying completed 5m confirmation")
    score = _quality_score(option_rvol, 0, direction is not None,
                           pullback and confirmation, option_spread_pct,
                           option_average_turnover, config)
    if score < config.minimum_score:
        rejections.append("Composite score below minimum")
    return ScanCandidate(
        symbol=contract.symbol, category="INDEX_OPTION", direction=direction,
        score=score, eligible=not rejections, last_price=spot_price,
        daily_move_pct=0, rvol=option_rvol, spread_pct=option_spread_pct,
        reasons=tuple(reasons), rejections=tuple(rejections), contract=contract,
    )
