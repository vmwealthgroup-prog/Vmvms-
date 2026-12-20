"""Small deterministic OHLC trade simulator and performance summary.

Entry occurs at the next candle open. If stop and target are both touched in
one candle, stop is assumed first (conservative OHLC-only ambiguity handling).
"""
from dataclasses import dataclass
from math import isfinite
from collections.abc import Sequence

from backend.app.market_data.models import Candle, validate_candle_batch
from backend.app.strategy.risk import TradeDirection


@dataclass(frozen=True, slots=True)
class SimulatedTrade:
    symbol: str
    direction: TradeDirection
    entry_time: str
    exit_time: str
    entry_price: float
    exit_price: float
    quantity: int
    gross_pnl: float
    estimated_costs: float
    net_pnl: float
    exit_reason: str


@dataclass(frozen=True, slots=True)
class PerformanceSummary:
    trades: int
    wins: int
    losses: int
    win_rate_pct: float
    gross_pnl: float
    estimated_costs: float
    net_pnl: float
    profit_factor: float | None
    max_drawdown: float


def simulate_trade(
    candles: Sequence[Candle],
    *,
    direction: TradeDirection,
    stop_price: float,
    target_price: float,
    quantity: int,
    slippage_per_unit: float = 0.0,
    fee_per_unit_per_side: float = 0.0,
) -> SimulatedTrade:
    """Simulate a signal at candles[0], entering at candles[1].open."""
    validate_candle_batch(list(candles))
    if len({c.symbol for c in candles}) != 1:
        raise ValueError("A trade simulation accepts one symbol")
    if len(candles) < 2:
        raise ValueError("At least one post-signal candle is required")
    numbers = (stop_price, target_price, slippage_per_unit, fee_per_unit_per_side)
    if any(not isfinite(x) for x in numbers) or min(stop_price, target_price) <= 0:
        raise ValueError("Stops and targets must be positive finite values")
    if slippage_per_unit < 0 or fee_per_unit_per_side < 0 or quantity < 1:
        raise ValueError("Quantity must be positive and costs non-negative")

    entry_bar = candles[1]
    entry = entry_bar.open
    if direction is TradeDirection.LONG and not stop_price < entry < target_price:
        raise ValueError("LONG requires stop < next-open entry < target")
    if direction is TradeDirection.SHORT and not target_price < entry < stop_price:
        raise ValueError("SHORT requires target < next-open entry < stop")

    exit_price = candles[-1].close
    exit_bar = candles[-1]
    reason = "DATA_END"
    for bar in candles[1:]:
        if direction is TradeDirection.LONG:
            stop_hit, target_hit = bar.low <= stop_price, bar.high >= target_price
        else:
            stop_hit, target_hit = bar.high >= stop_price, bar.low <= target_price
        if stop_hit:
            exit_price, exit_bar, reason = stop_price, bar, "STOP"
            break
        if target_hit:
            exit_price, exit_bar, reason = target_price, bar, "TARGET"
            break

    # Adverse slippage on both entry and exit, plus two-sided per-unit fees.
    if direction is TradeDirection.LONG:
        effective_entry = entry + slippage_per_unit
        effective_exit = exit_price - slippage_per_unit
        gross = (effective_exit - effective_entry) * quantity
    else:
        effective_entry = entry - slippage_per_unit
        effective_exit = exit_price + slippage_per_unit
        gross = (effective_entry - effective_exit) * quantity
    costs = 2 * fee_per_unit_per_side * quantity
    return SimulatedTrade(
        symbol=entry_bar.symbol,
        direction=direction,
        entry_time=entry_bar.timestamp.isoformat(),
        exit_time=exit_bar.timestamp.isoformat(),
        entry_price=entry,
        exit_price=exit_price,
        quantity=quantity,
        gross_pnl=gross,
        estimated_costs=costs,
        net_pnl=gross - costs,
        exit_reason=reason,
    )


def summarize_performance(trades: Sequence[SimulatedTrade]) -> PerformanceSummary:
    if not trades:
        return PerformanceSummary(0, 0, 0, 0.0, 0.0, 0.0, 0.0, None, 0.0)
    wins = sum(t.net_pnl > 0 for t in trades)
    losses = sum(t.net_pnl < 0 for t in trades)
    gross_profit = sum(t.net_pnl for t in trades if t.net_pnl > 0)
    gross_loss = -sum(t.net_pnl for t in trades if t.net_pnl < 0)
    equity_curve = peak = drawdown = 0.0
    for trade in trades:
        equity_curve += trade.net_pnl
        peak = max(peak, equity_curve)
        drawdown = max(drawdown, peak - equity_curve)
    gross_pnl = sum(t.gross_pnl for t in trades)
    costs = sum(t.estimated_costs for t in trades)
    return PerformanceSummary(
        trades=len(trades),
        wins=wins,
        losses=losses,
        win_rate_pct=100 * wins / len(trades),
        gross_pnl=gross_pnl,
        estimated_costs=costs,
        net_pnl=gross_pnl - costs,
        profit_factor=(gross_profit / gross_loss if gross_loss > 0 else None),
        max_drawdown=drawdown,
    )
