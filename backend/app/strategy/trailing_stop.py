"""Deterministic ATR trailing-stop calculator for paper position management.

This module computes a proposed stop only. It never modifies broker orders,
creates fills, or sends live requests. Stops are monotonic: they can tighten
but can never move away from the market.
"""
from dataclasses import dataclass
from math import ceil, floor, isfinite

from backend.app.strategy.risk import TradeDirection


@dataclass(frozen=True, slots=True)
class TrailingStopConfig:
    activation_r: float = 1.0
    atr_multiple: float = 2.0


@dataclass(frozen=True, slots=True)
class TrailingStopDecision:
    active: bool
    proposed_stop: float
    previous_stop: float
    favorable_excursion_r: float
    changed: bool
    reason: str


def _number(value: object, name: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if positive and result <= 0:
        raise ValueError(f"{name} must be positive")
    return result


def calculate_trailing_stop(
    *,
    direction: TradeDirection,
    entry_price: float,
    initial_stop: float,
    current_stop: float,
    favorable_extreme: float,
    atr: float,
    tick_size: float,
    config: TrailingStopConfig = TrailingStopConfig(),
) -> TrailingStopDecision:
    """Return a monotonic ATR stop using the best favorable price since entry.

    LONG uses the highest high and rounds the stop down to the valid tick.
    SHORT uses the lowest low and rounds the stop up to the valid tick.
    Activation occurs only after the favorable excursion reaches activation_r.
    """
    entry = _number(entry_price, "entry_price", positive=True)
    initial = _number(initial_stop, "initial_stop", positive=True)
    current = _number(current_stop, "current_stop", positive=True)
    extreme = _number(favorable_extreme, "favorable_extreme", positive=True)
    atr_value = _number(atr, "atr", positive=True)
    tick = _number(tick_size, "tick_size", positive=True)
    activation = _number(config.activation_r, "activation_r", positive=True)
    multiple = _number(config.atr_multiple, "atr_multiple", positive=True)

    if direction is TradeDirection.LONG:
        if not initial < entry or not initial <= current < extreme:
            raise ValueError("LONG requires initial stop < entry and current stop < favorable extreme")
        risk = entry - initial
        excursion = (extreme - entry) / risk
        if excursion < activation:
            return TrailingStopDecision(False, current, current, excursion, False,
                                        "Trailing stop not activated")
        raw = extreme - atr_value * multiple
        rounded = floor(raw / tick) * tick
        candidate = max(current, rounded)
        # A long stop must remain below the favorable extreme.
        if candidate >= extreme:
            candidate = floor((extreme - tick) / tick) * tick
        if candidate <= current:
            return TrailingStopDecision(True, current, current, excursion, False,
                                        "ATR stop did not tighten the existing stop")
    elif direction is TradeDirection.SHORT:
        if not initial > entry or not extreme < current <= initial:
            raise ValueError("SHORT requires initial stop > entry and favorable extreme < current stop")
        risk = initial - entry
        excursion = (entry - extreme) / risk
        if excursion < activation:
            return TrailingStopDecision(False, current, current, excursion, False,
                                        "Trailing stop not activated")
        raw = extreme + atr_value * multiple
        rounded = ceil(raw / tick) * tick
        candidate = min(current, rounded)
        if candidate <= extreme:
            candidate = ceil((extreme + tick) / tick) * tick
        if candidate >= current:
            return TrailingStopDecision(True, current, current, excursion, False,
                                        "ATR stop did not tighten the existing stop")
    else:
        raise ValueError("Unsupported trade direction")

    return TrailingStopDecision(
        active=True, proposed_stop=round(candidate, 10),
        previous_stop=current, favorable_excursion_r=excursion,
        changed=True, reason="ATR trailing stop tightened; broker update not submitted",
    )
