"""Fail-closed position sizing and portfolio risk gates for paper research."""
from dataclasses import dataclass
from math import floor, isfinite
from enum import StrEnum


class TradeDirection(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"


@dataclass(frozen=True, slots=True)
class RiskConfig:
    risk_per_trade_pct: float = 0.25
    max_daily_loss_pct: float = 1.0
    max_consecutive_losses: int = 2
    max_open_positions: int = 2
    minimum_reward_risk: float = 2.0


@dataclass(frozen=True, slots=True)
class RiskContext:
    start_of_day_equity: float
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    consecutive_losses: int = 0
    open_positions: int = 0
    kill_switch_active: bool = True
    already_holding_symbol: bool = False


@dataclass(frozen=True, slots=True)
class RiskDecision:
    approved: bool
    quantity: int
    lots: int
    allowed_risk_amount: float
    planned_reward_risk: float
    reason: str


def _finite_positive(value: float, name: str) -> None:
    if not isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a finite positive number")


def assess_trade(
    *,
    symbol: str,
    direction: TradeDirection,
    entry_price: float,
    stop_price: float,
    target_price: float,
    context: RiskContext,
    config: RiskConfig = RiskConfig(),
    estimated_cost_per_unit: float = 0.0,
    lot_size: int = 1,
) -> RiskDecision:
    """Approve or reject a proposed trade and calculate whole-unit quantity.

    For options, pass the option premium entry/stop/target, current contract
    lot_size, and estimated round-trip costs per option unit. Underlying index
    points must never be passed as option-premium risk.
    """
    if not symbol.strip():
        raise ValueError("Symbol is required")
    for value, name in ((entry_price, "entry_price"), (stop_price, "stop_price"),
                        (target_price, "target_price"), (context.start_of_day_equity, "equity")):
        _finite_positive(value, name)
    if not isfinite(estimated_cost_per_unit) or estimated_cost_per_unit < 0:
        raise ValueError("estimated_cost_per_unit must be finite and non-negative")
    if lot_size < 1:
        raise ValueError("lot_size must be a positive integer")
    if not 0 < config.risk_per_trade_pct <= 1:
        raise ValueError("risk_per_trade_pct must be in (0, 1]")
    if not 0 < config.max_daily_loss_pct <= 5:
        raise ValueError("max_daily_loss_pct must be in (0, 5]")
    if config.max_consecutive_losses < 1 or config.max_open_positions < 1:
        raise ValueError("Position and loss limits must be positive")
    if config.minimum_reward_risk < 1:
        raise ValueError("minimum_reward_risk must be at least 1")

    if context.kill_switch_active:
        return RiskDecision(False, 0, 0, 0.0, 0.0, "Global kill switch is active")
    if context.already_holding_symbol:
        return RiskDecision(False, 0, 0, 0.0, 0.0, "Position already exists for this symbol")
    if context.open_positions >= config.max_open_positions:
        return RiskDecision(False, 0, 0, 0.0, 0.0, "Maximum open positions reached")
    if context.consecutive_losses >= config.max_consecutive_losses:
        return RiskDecision(False, 0, 0, 0.0, 0.0, "Consecutive-loss limit reached")

    if direction is TradeDirection.LONG:
        if not stop_price < entry_price < target_price:
            raise ValueError("LONG requires stop < entry < target")
    elif direction is TradeDirection.SHORT:
        if not target_price < entry_price < stop_price:
            raise ValueError("SHORT requires target < entry < stop")
    else:
        raise ValueError("Unsupported trade direction")

    risk_distance = abs(entry_price - stop_price)
    reward_distance = abs(target_price - entry_price)
    rr = reward_distance / risk_distance
    if rr < config.minimum_reward_risk:
        return RiskDecision(False, 0, 0, 0.0, rr, "Planned reward/risk is below minimum")

    daily_loss_limit = context.start_of_day_equity * config.max_daily_loss_pct / 100
    current_day_loss = max(0.0, -(context.realized_pnl + context.unrealized_pnl))
    remaining_daily_capacity = daily_loss_limit - current_day_loss
    if remaining_daily_capacity <= 0:
        return RiskDecision(False, 0, 0, 0.0, rr, "Maximum daily loss reached")

    per_unit_risk = risk_distance + estimated_cost_per_unit
    configured_risk = context.start_of_day_equity * config.risk_per_trade_pct / 100
    allowed_risk = min(configured_risk, remaining_daily_capacity)
    raw_units = floor(allowed_risk / per_unit_risk)
    units = (raw_units // lot_size) * lot_size
    if units < lot_size:
        return RiskDecision(False, 0, 0, allowed_risk, rr, "Risk budget is insufficient for one lot/unit")

    return RiskDecision(
        approved=True,
        quantity=units,
        lots=units // lot_size,
        allowed_risk_amount=allowed_risk,
        planned_reward_risk=rr,
        reason="Approved by paper risk gates",
    )
