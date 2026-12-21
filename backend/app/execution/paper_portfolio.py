"""Composition root joining explicit paper fills to the position ledger."""
from backend.app.execution.paper_broker import PaperBroker, PaperOrder
from backend.app.execution.positions import (
    ExecutionMode, Position, PositionBook, PortfolioSnapshot,
)
from backend.app.execution.protocol import OrderSide


class PaperPortfolio:
    """Paper-only façade: broker fills are immediately applied to positions."""

    def __init__(self, broker: PaperBroker | None = None, book: PositionBook | None = None) -> None:
        self.broker = broker or PaperBroker()
        self.book = book or PositionBook()

    def submit(self, symbol: str, side: OrderSide, quantity: int, limit_price: float | None = None) -> PaperOrder:
        return self.broker.submit(symbol, side, quantity, limit_price)

    def fill_order(self, order_id: str, fill_price: float, quantity: int | None = None) -> Position:
        fill = self.broker.fill_order(order_id, fill_price, quantity)
        return self.book.apply_fill(fill)

    def get_position(self, symbol: str) -> Position:
        return self.book.get(symbol, ExecutionMode.PAPER)

    def snapshot(self) -> PortfolioSnapshot:
        return self.book.snapshot(ExecutionMode.PAPER)

    def list_orders(self) -> list[PaperOrder]:
        return self.broker.list_orders()
