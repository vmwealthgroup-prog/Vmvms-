"""Event-driven continuous scanner and paper-only orchestration.

The scanner evaluates each newly completed candle once. It never polls or
fabricates candles, never submits broker orders, and fails closed when fresh
quality inputs or a valid risk context are unavailable.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from threading import RLock
from typing import Callable, Mapping

from backend.app.execution.paper_broker import PaperBroker
from backend.app.execution.models import OrderStatus
from backend.app.market_data.history_store import CandleHistoryStore
from backend.app.market_data.models import Candle
from backend.app.market_data.quality import MarketQualityStore
from backend.app.market_data.volume_baseline import calculate_relative_volume
from backend.app.strategy.risk import RiskConfig, RiskContext, TradeDirection, assess_trade
from backend.app.strategy.scanner import ScannerConfig, scan_cash_candidate
from backend.app.strategy.signal_engine import SignalSide, evaluate_momentum_pullback


@dataclass(frozen=True, slots=True)
class ScannerRuntimeConfig:
    symbol: str
    quantity_cap: int
    start_of_day_equity: float
    max_daily_loss_rupees: float
    max_open_positions: int
    target_r_multiple: float
    minimum_rvol: float = 2.0
    risk_per_trade_pct: float = 0.25
    symbols: tuple[str, ...] | None = None

    @property
    def selected_symbols(self) -> tuple[str, ...]:
        """Return the complete selected F&O universe, retaining legacy single-symbol config."""
        return self.symbols if self.symbols is not None else (self.symbol,)

    def validate(self) -> None:
        if not isinstance(self.symbol, str) or not self.symbol.strip():
            raise ValueError("scanner symbol is required")
        selected = self.selected_symbols
        if not isinstance(selected, tuple) or not selected:
            raise ValueError("scanner symbols must be a non-empty tuple")
        if any(not isinstance(item, str) or not item.strip() for item in selected):
            raise ValueError("every scanner symbol must be a non-empty string")
        normalized = tuple(item.strip().upper() for item in selected)
        if len(set(normalized)) != len(normalized):
            raise ValueError("scanner symbols must be unique")
        for name, value in (
            ("quantity_cap", self.quantity_cap),
            ("max_open_positions", self.max_open_positions),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        for name, value in (
            ("start_of_day_equity", self.start_of_day_equity),
            ("max_daily_loss_rupees", self.max_daily_loss_rupees),
            ("target_r_multiple", self.target_r_multiple),
            ("minimum_rvol", self.minimum_rvol),
            ("risk_per_trade_pct", self.risk_per_trade_pct),
        ):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"{name} must be positive")
        if self.max_daily_loss_rupees >= self.start_of_day_equity:
            raise ValueError("daily loss limit must be below start-of-day equity")
        if self.max_daily_loss_rupees / self.start_of_day_equity * 100 > 5:
            raise ValueError("daily loss limit cannot exceed 5% of start-of-day equity")
        if self.target_r_multiple < 1:
            raise ValueError("target_r_multiple must be at least 1")
        if self.risk_per_trade_pct > 1:
            raise ValueError("risk_per_trade_pct cannot exceed 1%")


class ContinuousPaperScanner:
    """Single-run, event-driven completed-candle scanner with deduplication."""

    def __init__(
        self,
        *,
        history: CandleHistoryStore,
        quality: MarketQualityStore,
        broker: PaperBroker,
        config_provider: Callable[[], ScannerRuntimeConfig],
        risk_context_provider: Callable[[], RiskContext],
        quality_config: ScannerConfig = ScannerConfig(),
    ) -> None:
        self.history = history
        self.quality = quality
        self.broker = broker
        self.config_provider = config_provider
        self.risk_context_provider = risk_context_provider
        self.quality_config = quality_config
        self._lock = RLock()
        self._running = False
        self._kill_switch = True
        self._signal_only = False
        self._last_processed: dict[str, datetime] = {};
        self._last_event: dict[str, object] | None = None
        self._counts = {"candles": 0, "signals": 0, "orders": 0, "rejected": 0}
        self._started_at: str | None = None
        self._last_error: str | None = None

    def start(self) -> dict[str, object]:
        with self._lock:
            if self._running:
                raise RuntimeError("Continuous scanner is already running")
            if self.broker.entries_paused:
                raise RuntimeError("Paper kill switch is active; clear it before starting")
            config = self.config_provider()
            config.validate()
            self._running = True
            self._kill_switch = False
            self._started_at = datetime.now(timezone.utc).isoformat()
            self._last_error = None
            return self.status()

    def start_signal_only(self) -> dict[str, object]:
        """Start feed-driven signal discovery without clearing any broker kill switch.

        This mode never requires broker entry activation, never evaluates order
        sizing, and never submits orders. It is suitable for live-data scanning
        while all execution controls remain locked.
        """
        with self._lock:
            if self._running:
                raise RuntimeError("Continuous scanner is already running")
            config = self.config_provider()
            config.validate()
            self._signal_only = True
            self._running = True
            self._started_at = datetime.now(timezone.utc).isoformat()
            self._last_error = None
            return self.status()

    def stop(self) -> dict[str, object]:
        with self._lock:
            self._running = False
            self._signal_only = False
            return self.status()

    def activate_kill_switch(self) -> dict[str, object]:
        with self._lock:
            self._kill_switch = True
            self._running = False
            self.broker.pause_entries()
            return self.status()

    def clear_kill_switch(self) -> dict[str, object]:
        """Explicit local operator action; never called by scanner start."""
        with self._lock:
            self.broker.resume_entries()
            self._kill_switch = False
            return self.status()

    def status(self) -> dict[str, object]:
        with self._lock:
            return {
                "running": self._running,
                "kill_switch_active": self._kill_switch or self.broker.entries_paused,
                "mode": "PAPER",
                "execution_mode": "SIGNAL_ONLY" if self._signal_only else "PAPER_PREVIEW",
                "started_at": self._started_at,
                "last_processed": {
                    key: value.isoformat() for key, value in self._last_processed.items()
                },
                "last_event": self._last_event,
                "last_error": self._last_error,
                **self._counts,
                "live_execution_enabled": False,
                "broker_execution_enabled": False,
            }

    def _risk_context_with_pending_orders(self, context: RiskContext, symbol: str) -> RiskContext:
        """Count outstanding paper entries against position and duplicate-symbol gates."""
        active_statuses = {
            OrderStatus.PENDING,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.CANCEL_PENDING,
        }
        active_orders = [
            order for order in self.broker.list_orders()
            if order.status in active_statuses
        ]
        return replace(
            context,
            open_positions=context.open_positions + len(active_orders),
            already_holding_symbol=(
                context.already_holding_symbol
                or any(order.symbol == symbol for order in active_orders)
            ),
        )

    def on_completed_candle(self, candle: Candle) -> dict[str, object] | None:
        """Append one real completed candle and evaluate it at most once."""
        try:
            appended = self.history.append(candle)
        except (TypeError, ValueError):
            # A malformed, conflicting or out-of-order bar must not terminate
            # the upstream market-data task.
            with self._lock:
                self._last_error = "Completed candle rejected by history validation"
                self._last_event = {
                    "event": "CANDLE_REJECTED",
                    "symbol": getattr(candle, "symbol", None),
                    "reason": self._last_error,
                }
            return self._last_event
        # Historical warm-up and live feed can overlap at the boundary.
        # Never evaluate a bar that was already present in the shared history.
        if not appended:
            return None
        with self._lock:
            if not self._running or (
                not self._signal_only and (self._kill_switch or self.broker.entries_paused)
            ):
                return None
            previous = self._last_processed.get(candle.symbol)
            if previous is not None and candle.timestamp <= previous:
                return None
            self._last_processed[candle.symbol] = candle.timestamp
            self._counts["candles"] += 1
            runtime_config = self.config_provider()
            if candle.symbol.strip().upper() not in {
                item.strip().upper() for item in runtime_config.selected_symbols
            }:
                return None
            candles = self.history.get(candle.symbol)
            if len(candles) < 201:
                self._last_event = {"event": "WARMING_UP", "symbol": candle.symbol,
                                    "candles": len(candles), "required": 201}
                return self._last_event
            snapshot = self.quality.get(candle.symbol)
            if snapshot is None:
                self._last_event = {"event": "QUALITY_UNAVAILABLE", "symbol": candle.symbol,
                                    "reason": "Fresh bid/ask and daily-move inputs are required"}
                return self._last_event
            rvol_result = calculate_relative_volume(candles)
            if rvol_result is None:
                self._last_event = {"event": "RVOL_WARMING_UP", "symbol": candle.symbol}
                return self._last_event
            try:
                candidate = scan_cash_candidate(
                    candle.symbol, candles,
                    daily_move_pct=snapshot.daily_move_pct,
                    rvol=rvol_result.rvol,
                    spread_pct=snapshot.spread_pct,
                    average_turnover=snapshot.average_turnover,
                    config=self.quality_config,
                )
                if not candidate.eligible:
                    self._last_event = {
                        "event": "CANDIDATE_REJECTED", "symbol": candle.symbol,
                        "score": candidate.score, "reasons": list(candidate.rejections),
                    }
                    self._counts["rejected"] += 1
                    return self._last_event
                signal = evaluate_momentum_pullback(
                    candles, rvol=rvol_result.rvol,
                    minimum_rvol=self.config_provider().minimum_rvol,
                )
                if signal is None:
                    self._last_event = {"event": "NO_SIGNAL", "symbol": candle.symbol}
                    return self._last_event
                self._counts["signals"] += 1
                if self._signal_only:
                    self._last_event = {
                        "event": "SIGNAL_READY",
                        "symbol": signal.symbol,
                        "side": signal.side.value,
                        "candle_timestamp": signal.candle_timestamp,
                        "entry": signal.trigger_price,
                        "stop": signal.invalidation_price,
                        "order_submitted": False,
                        "execution_enabled": False,
                        "reason": "Validated market signal only; broker kill switch remains active and no order sizing or submission was attempted",
                    }
                    return self._last_event
                config = self.config_provider()
                config.validate()
                direction = TradeDirection.LONG if signal.side is SignalSide.BUY else TradeDirection.SHORT
                entry, stop = signal.trigger_price, signal.invalidation_price
                distance = abs(entry - stop)
                target = entry + distance * config.target_r_multiple if direction is TradeDirection.LONG else entry - distance * config.target_r_multiple
                context = self._risk_context_with_pending_orders(
                    self.risk_context_provider(), signal.symbol
                )
                daily_pct = config.max_daily_loss_rupees / config.start_of_day_equity * 100
                risk_config = RiskConfig(
                    risk_per_trade_pct=config.risk_per_trade_pct,
                    max_daily_loss_pct=daily_pct,
                    max_open_positions=config.max_open_positions,
                    minimum_reward_risk=config.target_r_multiple,
                )
                decision = assess_trade(
                    symbol=signal.symbol, direction=direction,
                    entry_price=entry, stop_price=stop, target_price=target,
                    context=context, config=risk_config,
                )
                if not decision.approved:
                    self._last_event = {"event": "RISK_REJECTED", "symbol": signal.symbol,
                                        "reason": decision.reason}
                    self._counts["rejected"] += 1
                    return self._last_event
                quantity = min(decision.quantity, config.quantity_cap)
                if quantity < 1:
                    self._last_event = {"event": "RISK_REJECTED", "symbol": signal.symbol,
                                        "reason": "Risk-approved quantity is below configured cap"}
                    self._counts["rejected"] += 1
                    return self._last_event
                # Scanner output is signal-only. Order submission belongs to a
                # separate, explicitly approved execution workflow.
                self._last_event = {
                    "event": "PAPER_SIGNAL_READY", "symbol": signal.symbol,
                    "side": signal.side.value,
                    "candle_timestamp": signal.candle_timestamp,
                    "quantity_preview": quantity,
                    "entry": entry, "stop": stop, "target": target,
                    "risk_amount": decision.allowed_risk_amount,
                    "reward_risk": decision.planned_reward_risk,
                    "order_submitted": False,
                    "reason": "Signal passed validation and risk preview; manual execution approval is still required",
                }
                return self._last_event
            except (ValueError, RuntimeError) as exc:
                self._last_error = str(exc)
                self._last_event = {"event": "SCAN_ERROR", "symbol": candle.symbol,
                                    "reason": "Scanner input or risk validation failed"}
                self._counts["rejected"] += 1
                return self._last_event
