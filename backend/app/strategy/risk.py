"""Fail-closed position sizing and portfolio risk gates for paper research."""
from dataclasses import dataclass
from enum import StrEnum
from math import floor, isfinite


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


def _finite_number(value: object, name: str, *, positive: bool = False,
                   non_negative: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError(f"{name} must be a finite number")
    number = float(value)
    if positive and number <= 0:
        raise ValueError(f"{name} must be positive")
    if non_negative and number < 0:
        raise ValueError(f"{name} must be non-negative")
    return number


def _positive_integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def validate_risk_config(config: RiskConfig) -> None:
    if not isinstance(config, RiskConfig):
        raise ValueError("config must be a RiskConfig")
    risk_pct = _finite_number(config.risk_per_trade_pct, "risk_per_trade_pct", positive=True)
    daily_pct = _finite_number(config.max_daily_loss_pct, "max_daily_loss_pct", positive=True)
    rr = _finite_number(config.minimum_reward_risk, "minimum_reward_risk", positive=True)
    if risk_pct > 1:
        raise ValueError("risk_per_trade_pct must be in (0, 1]")
    if daily_pct > 5:
        raise ValueError("max_daily_loss_pct must be in (0, 5]")
    if rr < 1:
        raise ValueError("minimum_reward_risk must be at least 1")
    _positive_integer(config.max_consecutive_losses, "max_consecutive_losses")
    _positive_integer(config.max_open_positions, "max_open_positions")


def _validate_context(context: RiskContext) -> float:
    if not isinstance(context, RiskContext):
        raise ValueError("context must be a RiskContext")
    equity = _finite_number(context.start_of_day_equity, "equity", positive=True)
    _finite_number(context.realized_pnl, "realized_pnl")
    _finite_number(context.unrealized_pnl, "unrealized_pnl")
    for value, name in ((context.consecutive_losses, "consecutive_losses"),
                        (context.open_positions, "open_positions")):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if not isinstance(context.kill_switch_active, bool):
        raise ValueError("kill_switch_active must be boolean")
    if not isinstance(context.already_holding_symbol, bool):
        raise ValueError("already_holding_symbol must be boolean")
    return equity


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
    """Approve/reject a trade and calculate whole-unit quantity.

    For options, use option-premium entry/stop/target, the current contract
    lot_size, and estimated round-trip costs per option unit.
    """
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("Symbol is required")
    entry = _finite_number(entry_price, "entry_price", positive=True)
    stop = _finite_number(stop_price, "stop_price", positive=True)
    target = _finite_number(target_price, "target_price", positive=True)
    costs = _finite_number(estimated_cost_per_unit, "estimated_cost_per_unit", non_negative=True)
    lot_size = _positive_integer(lot_size, "lot_size")
    equity = _validate_context(context)
    validate_risk_config(config)

    if context.kill_switch_active:
        return RiskDecision(False, 0, 0, 0.0, 0.0, "Global kill switch is active")
    if context.already_holding_symbol:
        return RiskDecision(False, 0, 0, 0.0, 0.0, "Position already exists for this symbol")
    if context.open_positions >= config.max_open_positions:
        return RiskDecision(False, 0, 0, 0.0, 0.0, "Maximum open positions reached")
    if context.consecutive_losses >= config.max_consecutive_losses:
        return RiskDecision(False, 0, 0, 0.0, 0.0, "Consecutive-loss limit reached")

    if direction is TradeDirection.LONG:
        if not stop < entry < target:
            raise ValueError("LONG requires stop < entry < target")
    elif direction is TradeDirection.SHORT:
        if not target < entry < stop:
            raise ValueError("SHORT requires target < entry < stop")
    else:
        raise ValueError("Unsupported trade direction")

    risk_distance = abs(entry - stop)
    reward_distance = abs(target - entry)
    rr = reward_distance / risk_distance
    if rr < config.minimum_reward_risk:
        return RiskDecision(False, 0, 0, 0.0, rr, "Planned reward/risk is below minimum")

    daily_loss_limit = equity * config.max_daily_loss_pct / 100
    current_day_loss = max(0.0, -(context.realized_pnl + context.unrealized_pnl))
    remaining_daily_capacity = daily_loss_limit - current_day_loss
    if remaining_daily_capacity <= 0:
        return RiskDecision(False, 0, 0, 0.0, rr, "Maximum daily loss reached")

    per_unit_risk = risk_distance + costs
    configured_risk = equity * config.risk_per_trade_pct / 100
    allowed_risk = min(configured_risk, remaining_daily_capacity)
    raw_units = floor(allowed_risk / per_unit_risk)
    units = (raw_units // lot_size) * lot_size
    if units < lot_size:
        return RiskDecision(False, 0, 0, allowed_risk, rr, "Risk budget is insufficient for one lot/unit")

    return RiskDecision(
        approved=True, quantity=units, lots=units // lot_size,
        allowed_risk_amount=allowed_risk, planned_reward_risk=rr,
        reason="Approved by paper risk gates",
    )
