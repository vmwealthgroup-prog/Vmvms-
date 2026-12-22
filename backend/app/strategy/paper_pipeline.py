"""Fail-closed replay-to-paper orchestration; no live execution or fills."""
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from math import isfinite

from backend.app.execution.paper_broker import OrderSide, PaperBroker
from backend.app.market_data.models import Candle
from backend.app.market_data.replay import replay_completed_candles
from backend.app.strategy.risk import RiskConfig, RiskContext, TradeDirection, assess_trade, validate_risk_config
from backend.app.strategy.signal_engine import SignalSide, evaluate_momentum_pullback


@dataclass(frozen=True, slots=True)
class PaperPipelineEvent:
    candle_timestamp: str
    symbol: str
    event: str
    reason: str
    order_id: str | None = None
    quantity: int = 0


@dataclass(frozen=True, slots=True)
class PaperPipelineResult:
    candles_replayed: int
    signals_evaluated: int
    orders_submitted: int
    events: tuple[PaperPipelineEvent, ...]


def run_paper_replay(
    candles: Sequence[Candle], *, rvol_by_timestamp: Mapping[str, float],
    start_of_day_equity: float, broker: PaperBroker,
    risk_context: RiskContext | None = None,
    risk_config: RiskConfig = RiskConfig(), reward_risk_multiple: float = 2.0,
    estimated_cost_per_unit: float = 0.0, lot_size: int = 1,
    minimum_rvol: float = 2.0,
) -> PaperPipelineResult:
    """Replay completed candles, risk-check signals, and create pending paper orders.

    For options, candles and prices must be actual option-premium data and
    lot_size must come from the current contract master. No underlying-to-premium
    conversion is performed. A pending order is not a fill or open position.
    """
    if not isinstance(candles, Sequence) or isinstance(candles, (str, bytes)) or not candles:
        raise ValueError("Paper replay requires a non-empty candle sequence")
    if not isinstance(broker, PaperBroker):
        raise ValueError("broker must be a PaperBroker instance")
    if not isinstance(rvol_by_timestamp, Mapping):
        raise ValueError("rvol_by_timestamp must be a mapping")
    if isinstance(start_of_day_equity, bool) or not isinstance(start_of_day_equity, (int, float)) or not isfinite(start_of_day_equity) or start_of_day_equity <= 0:
        raise ValueError("start_of_day_equity must be finite and positive")
    if isinstance(reward_risk_multiple, bool) or not isinstance(reward_risk_multiple, (int, float)) or not isfinite(reward_risk_multiple) or reward_risk_multiple <= 0:
        raise ValueError("reward_risk_multiple must be finite and positive")
    if not isinstance(risk_config, RiskConfig):
        raise ValueError("risk_config must be a RiskConfig instance")
    validate_risk_config(risk_config)
    if reward_risk_multiple < risk_config.minimum_reward_risk:
        raise ValueError("Reward/risk multiple is below configured minimum")
    if isinstance(estimated_cost_per_unit, bool) or not isinstance(estimated_cost_per_unit, (int, float)) or not isfinite(estimated_cost_per_unit) or estimated_cost_per_unit < 0:
        raise ValueError("estimated_cost_per_unit must be finite and non-negative")
    if isinstance(lot_size, bool) or not isinstance(lot_size, int) or lot_size < 1:
        raise ValueError("lot_size must be a positive integer")
    if isinstance(minimum_rvol, bool) or not isinstance(minimum_rvol, (int, float)) or not isfinite(minimum_rvol) or minimum_rvol <= 0:
        raise ValueError("minimum_rvol must be finite and positive")
    if risk_context is not None and not isinstance(risk_context, RiskContext):
        raise ValueError("risk_context must be a RiskContext instance")
    context = risk_context or RiskContext(
        start_of_day_equity=start_of_day_equity, kill_switch_active=True
    )
    if context.start_of_day_equity != start_of_day_equity:
        raise ValueError("Risk context equity must match start_of_day_equity")

    events: list[PaperPipelineEvent] = []
    submitted: set[str] = set()
    reserved_pending_risk = 0.0
    replayed = signals = orders = 0
    for step in replay_completed_candles(candles):
        replayed += 1
        if len(step.history) < 201:
            continue
        timestamp = step.candle.timestamp.isoformat()
        rvol = rvol_by_timestamp.get(timestamp)
        if rvol is None:
            continue
        signal = evaluate_momentum_pullback(
            step.history, rvol=rvol, minimum_rvol=minimum_rvol
        )
        if signal is None:
            continue
        signals += 1
        direction = TradeDirection.LONG if signal.side is SignalSide.BUY else TradeDirection.SHORT
        entry, stop = signal.trigger_price, signal.invalidation_price
        distance = abs(entry - stop)
        target = entry + distance * reward_risk_multiple if direction is TradeDirection.LONG else entry - distance * reward_risk_multiple
        decision = assess_trade(
            symbol=signal.symbol, direction=direction, entry_price=entry,
            stop_price=stop, target_price=target,
            context=RiskContext(
                start_of_day_equity=context.start_of_day_equity,
                realized_pnl=context.realized_pnl,
                # Reserve worst-case stop risk for pending orders so multiple
                # unfilled entries cannot each consume the same daily risk budget.
                unrealized_pnl=context.unrealized_pnl - reserved_pending_risk,
                consecutive_losses=context.consecutive_losses,
                open_positions=context.open_positions + len(submitted),
                kill_switch_active=context.kill_switch_active,
                already_holding_symbol=context.already_holding_symbol or signal.symbol in submitted,
            ),
            config=risk_config, estimated_cost_per_unit=estimated_cost_per_unit,
            lot_size=lot_size,
        )
        if not decision.approved:
            events.append(PaperPipelineEvent(timestamp, signal.symbol, "RISK_REJECTED", decision.reason))
            continue
        side = OrderSide.BUY if direction is TradeDirection.LONG else OrderSide.SELL
        try:
            order = broker.submit(signal.symbol, side, decision.quantity, limit_price=entry)
        except ValueError as exc:
            events.append(PaperPipelineEvent(timestamp, signal.symbol, "BROKER_REJECTED", str(exc)))
            continue
        submitted.add(signal.symbol)
        reserved_pending_risk += decision.quantity * (distance + estimated_cost_per_unit)
        orders += 1
        events.append(PaperPipelineEvent(
            timestamp, signal.symbol, "PAPER_ORDER_PENDING",
            "Risk approved; pending paper order only; no fill assumed",
            order_id=order.order_id, quantity=decision.quantity,
        ))
    return PaperPipelineResult(replayed, signals, orders, tuple(events))
