"""Fill-driven net position accounting and portfolio snapshots.

This module is deliberately broker-agnostic. It consumes confirmed fills only;
pending orders and strategy signals never create positions.
"""
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite

from backend.app.execution.protocol import OrderSide


class ExecutionMode(StrEnum):
    PAPER = "PAPER"
    LIVE = "LIVE"


@dataclass(frozen=True, slots=True)
class ExecutionFill:
    fill_id: str
    order_id: str
    symbol: str
    side: OrderSide
    quantity: int
    price: float
    execution_mode: ExecutionMode = ExecutionMode.PAPER
    multiplier: float = 1.0


@dataclass(frozen=True, slots=True)
class Position:
    symbol: str
    execution_mode: ExecutionMode
    signed_quantity: int
    average_price: float
    mark_price: float | None
    realized_pnl: float
    unrealized_pnl: float

    @property
    def quantity(self) -> int:
        return abs(self.signed_quantity)

    @property
    def side(self) -> str | None:
        if self.signed_quantity > 0:
            return "LONG"
        if self.signed_quantity < 0:
            return "SHORT"
        return None


@dataclass(frozen=True, slots=True)
class PortfolioSnapshot:
    positions: tuple[Position, ...]
    realized_pnl: float
    unrealized_pnl: float

    @property
    def total_pnl(self) -> float:
        return self.realized_pnl + self.unrealized_pnl


class PositionBook:
    """In-memory position ledger keyed by (execution mode, symbol).

    PnL excludes fees, taxes, funding and slippage unless reflected in fill
    prices. Cash balance and buying-power accounting are intentionally outside
    this ledger and must not be inferred from these snapshots.
    """

    def __init__(self) -> None:
        self._positions: dict[tuple[ExecutionMode, str], dict[str, float | int | None]] = {}
        self._processed_fills: dict[str, ExecutionFill] = {}

    def apply_fill(self, fill: ExecutionFill) -> Position:
        if not fill.fill_id.strip() or not fill.order_id.strip() or not fill.symbol.strip():
            raise ValueError("Fill ID, order ID and symbol are required")
        if fill.fill_id in self._processed_fills:
            if self._processed_fills[fill.fill_id] != fill:
                raise ValueError("Fill ID was already processed with different details")
            return self.get(fill.symbol, fill.execution_mode)
        if not isinstance(fill.side, OrderSide):
            raise ValueError("Unsupported fill side")
        if not isinstance(fill.execution_mode, ExecutionMode):
            raise ValueError("Unsupported execution mode")
        if isinstance(fill.quantity, bool) or fill.quantity <= 0:
            raise ValueError("Fill quantity must be a positive integer")
        if not isinstance(fill.quantity, int):
            raise ValueError("Fill quantity must be a positive integer")
        if not isfinite(fill.price) or fill.price <= 0:
            raise ValueError("Fill price must be finite and positive")
        if not isfinite(fill.multiplier) or fill.multiplier <= 0:
            raise ValueError("Fill multiplier must be finite and positive")

        key = (fill.execution_mode, fill.symbol)
        current = self._positions.get(key, {
            "signed_quantity": 0, "average_price": 0.0,
            "realized_pnl": 0.0, "mark_price": None, "multiplier": fill.multiplier,
        })
        if current["multiplier"] != fill.multiplier and current["signed_quantity"] != 0:
            raise ValueError("Cannot change multiplier while a position is open")

        signed_fill = fill.quantity if fill.side is OrderSide.BUY else -fill.quantity
        old_qty = int(current["signed_quantity"])
        old_avg = float(current["average_price"])
        realized = float(current["realized_pnl"])
        new_qty = old_qty + signed_fill

        if old_qty == 0 or (old_qty > 0) == (signed_fill > 0):
            total = abs(old_qty) + fill.quantity
            average = ((abs(old_qty) * old_avg) + (fill.quantity * fill.price)) / total
        else:
            closed = min(abs(old_qty), fill.quantity)
            realized += closed * (fill.price - old_avg) * (1 if old_qty > 0 else -1) * fill.multiplier
            if new_qty == 0:
                average = 0.0
            elif (new_qty > 0) != (old_qty > 0):
                average = fill.price
            else:
                average = old_avg

        self._positions[key] = {
            "signed_quantity": new_qty,
            "average_price": average,
            "realized_pnl": realized,
            "mark_price": current["mark_price"],
            "multiplier": fill.multiplier,
        }
        self._processed_fills[fill.fill_id] = fill
        return self.get(fill.symbol, fill.execution_mode)

    def mark(self, symbol: str, price: float, execution_mode: ExecutionMode = ExecutionMode.PAPER) -> Position:
        if not symbol.strip():
            raise ValueError("Symbol is required")
        if not isfinite(price) or price <= 0:
            raise ValueError("Mark price must be finite and positive")
        key = (execution_mode, symbol)
        if key not in self._positions:
            raise ValueError("Cannot mark an unknown position")
        self._positions[key]["mark_price"] = price
        return self.get(symbol, execution_mode)

    def get(self, symbol: str, execution_mode: ExecutionMode = ExecutionMode.PAPER) -> Position:
        data = self._positions.get((execution_mode, symbol))
        if data is None:
            return Position(symbol, execution_mode, 0, 0.0, None, 0.0, 0.0)
        qty = int(data["signed_quantity"])
        average = float(data["average_price"])
        mark = data["mark_price"]
        unrealized = 0.0 if mark is None else (float(mark) - average) * qty * float(data["multiplier"])
        return Position(
            symbol=symbol, execution_mode=execution_mode, signed_quantity=qty,
            average_price=average, mark_price=None if mark is None else float(mark),
            realized_pnl=float(data["realized_pnl"]), unrealized_pnl=unrealized,
        )

    def list_positions(self, execution_mode: ExecutionMode | None = None) -> list[Position]:
        keys = sorted(self._positions, key=lambda item: (item[0].value, item[1]))
        positions = [self.get(symbol, mode) for mode, symbol in keys]
        return [p for p in positions if p.signed_quantity != 0 and (execution_mode is None or p.execution_mode is execution_mode)]

    def snapshot(self, execution_mode: ExecutionMode | None = None) -> PortfolioSnapshot:
        # Realized P&L must survive a position becoming flat. list_positions()
        # intentionally omits flat positions, so calculate P&L from every
        # ledger entry while exposing only currently open positions.
        keys = sorted(self._positions, key=lambda item: (item[0].value, item[1]))
        ledger = [
            self.get(symbol, mode)
            for mode, symbol in keys
            if execution_mode is None or mode is execution_mode
        ]
        positions = tuple(p for p in ledger if p.signed_quantity != 0)
        return PortfolioSnapshot(
            positions=positions,
            realized_pnl=sum(p.realized_pnl for p in ledger),
            unrealized_pnl=sum(p.unrealized_pnl for p in ledger),
        )
