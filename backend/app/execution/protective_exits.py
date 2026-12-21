"""Paper-only candle-triggered protective exits for fill-backed positions.

The manager never touches a live broker. Entry protection is registered against
an existing paper order ID and is evaluated only on completed candles.
"""
from dataclasses import dataclass, replace
from math import isfinite

from backend.app.execution.models import OrderStatus
from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protocol import OrderSide
from backend.app.market_data.models import Candle


@dataclass(frozen=True, slots=True)
class ProtectiveExit:
    entry_order_id: str
    symbol: str
    entry_side: OrderSide
    stop_price: float
    target_price: float
    exit_order_id: str | None = None
    completed: bool = False


class PaperProtectiveExitManager:
    """Conservative stop/target simulation backed by PaperPortfolio fills.

    If a completed candle touches both stop and target, the stop is selected.
    Stop gaps are filled at the worse of the stop and candle open. Targets are
    filled at the target price. These are simulation rules, not execution
    guarantees for a live venue.
    """

    def __init__(self, portfolio: PaperPortfolio) -> None:
        if not isinstance(portfolio, PaperPortfolio):
            raise ValueError("A PaperPortfolio is required")
        self.portfolio = portfolio
        self._protections: dict[str, ProtectiveExit] = {}

    def register(
        self, entry_order_id: str, stop_price: float, target_price: float,
    ) -> ProtectiveExit:
        order = next(
            (item for item in self.portfolio.list_orders()
             if item.order_id == entry_order_id),
            None,
        )
        if order is None:
            raise ValueError("Unknown paper entry order")
        if order.side not in {OrderSide.BUY, OrderSide.SELL}:
            raise ValueError("Unsupported entry side")
        if (
            isinstance(stop_price, bool) or not isinstance(stop_price, (int, float))
            or not isfinite(stop_price) or stop_price <= 0
            or isinstance(target_price, bool) or not isinstance(target_price, (int, float))
            or not isfinite(target_price) or target_price <= 0
        ):
            raise ValueError("Stop and target must be finite positive prices")
        if order.side is OrderSide.BUY and not stop_price < target_price:
            raise ValueError("Long protection requires stop below target")
        if order.side is OrderSide.SELL and not target_price < stop_price:
            raise ValueError("Short protection requires target below stop")
        existing = self._protections.get(entry_order_id)
        if existing is not None:
            if (existing.stop_price, existing.target_price) != (float(stop_price), float(target_price)):
                raise ValueError("Entry protection is already registered with different levels")
            return existing
        if any(
            not item.completed and item.symbol == order.symbol
            for item in self._protections.values()
        ):
            raise ValueError("An active protective plan already exists for this symbol")
        plan = ProtectiveExit(
            entry_order_id=entry_order_id, symbol=order.symbol,
            entry_side=order.side, stop_price=float(stop_price),
            target_price=float(target_price),
        )
        self._protections[entry_order_id] = plan
        return plan

    def process_completed_candle(self, candle: Candle) -> list[dict[str, object]]:
        if not isinstance(candle, Candle) or not candle.complete:
            raise ValueError("A completed candle is required")
        events: list[dict[str, object]] = []
        for entry_id, plan in list(self._protections.items()):
            if plan.completed or plan.symbol != candle.symbol or plan.exit_order_id:
                continue
            entry = next(
                (item for item in self.portfolio.list_orders()
                 if item.order_id == entry_id),
                None,
            )
            if entry is None:
                continue
            if entry.status in {OrderStatus.CANCELLED, OrderStatus.REJECTED, OrderStatus.EXPIRED} and entry.filled_quantity == 0:
                self._protections[entry_id] = replace(plan, completed=True)
                continue
            position = self.portfolio.get_position(plan.symbol)
            if position.signed_quantity == 0:
                continue
            if position.quantity > entry.filled_quantity:
                raise RuntimeError("Open position exceeds the fills covered by this protection")
            if plan.entry_side is OrderSide.BUY and position.signed_quantity < 0:
                raise RuntimeError("Position direction no longer matches protected entry")
            if plan.entry_side is OrderSide.SELL and position.signed_quantity > 0:
                raise RuntimeError("Position direction no longer matches protected entry")

            is_long = position.signed_quantity > 0
            stop_hit = candle.low <= plan.stop_price if is_long else candle.high >= plan.stop_price
            target_hit = candle.high >= plan.target_price if is_long else candle.low <= plan.target_price
            if not stop_hit and not target_hit:
                continue

            # Stop wins ambiguous OHLC bars. A stop gap is priced adversely.
            if stop_hit:
                exit_price = min(candle.open, plan.stop_price) if is_long else max(candle.open, plan.stop_price)
                reason = "STOP_LOSS"
            else:
                exit_price = plan.target_price
                reason = "TARGET"
            exit_side = OrderSide.SELL if is_long else OrderSide.BUY
            quantity = position.quantity
            # Cancel any unfilled entry remainder before flattening current exposure.
            if entry.status in {OrderStatus.PENDING, OrderStatus.PARTIALLY_FILLED}:
                self.portfolio.cancel_order(entry_id)
            exit_order = self.portfolio.submit_exit(
                plan.symbol, exit_side, quantity, limit_price=exit_price
            )
            self.portfolio.fill_order(exit_order.order_id, exit_price, quantity=quantity)
            final_position = self.portfolio.get_position(plan.symbol)
            self._protections[entry_id] = ProtectiveExit(
                entry_order_id=entry_id, symbol=plan.symbol,
                entry_side=plan.entry_side, stop_price=plan.stop_price,
                target_price=plan.target_price, exit_order_id=exit_order.order_id,
                completed=final_position.signed_quantity == 0,
            )
            events.append({
                "event": "PROTECTIVE_EXIT_FILLED",
                "reason": reason,
                "symbol": plan.symbol,
                "entry_order_id": entry_id,
                "exit_order_id": exit_order.order_id,
                "quantity": quantity,
                "fill_price": exit_price,
                "remaining_position": final_position.signed_quantity,
                "execution_mode": "PAPER",
            })
        return events
