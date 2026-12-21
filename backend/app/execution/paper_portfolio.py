"""Paper-only façade joining broker fills, durable journal and positions."""
from backend.app.execution.journal import SQLiteFillJournal
from backend.app.execution.paper_broker import PaperBroker, PaperOrder
from backend.app.execution.positions import (
    ExecutionMode, Position, PositionBook, PortfolioSnapshot,
)
from backend.app.execution.protocol import OrderSide


class PaperPortfolio:
    """Paper portfolio with optional durable fill replay on process restart.

    Pending orders remain in-memory. Only confirmed fills are journaled; cash,
    margin and broker account balances are not represented by this service.
    """

    def __init__(
        self,
        broker: PaperBroker | None = None,
        book: PositionBook | None = None,
        journal: SQLiteFillJournal | None = None,
    ) -> None:
        self.broker = broker or PaperBroker()
        self.book = book or PositionBook()
        self.journal = journal
        if self.journal is not None:
            for fill in self.journal.load_fills():
                self.book.apply_fill(fill)

    def submit(self, symbol: str, side: OrderSide, quantity: int, limit_price: float | None = None) -> PaperOrder:
        return self.broker.submit(symbol, side, quantity, limit_price)

    def fill_order(self, order_id: str, fill_price: float, quantity: int | None = None) -> Position:
        fill = self.broker.fill_order(order_id, fill_price, quantity)
        if self.journal is not None:
            self.journal.append(fill)
        return self.book.apply_fill(fill)

    def get_position(self, symbol: str) -> Position:
        return self.book.get(symbol, ExecutionMode.PAPER)

    def snapshot(self) -> PortfolioSnapshot:
        return self.book.snapshot(ExecutionMode.PAPER)

    def list_orders(self) -> list[PaperOrder]:
        return self.broker.list_orders()
