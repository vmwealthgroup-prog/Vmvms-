"""Paper-only façade joining durable broker orders, fills and positions."""
from backend.app.execution.journal import SQLiteFillJournal, SQLitePaperOrderStore
from backend.app.execution.paper_broker import PaperBroker, PaperOrder
from backend.app.execution.positions import (
    ExecutionMode, Position, PositionBook, PortfolioSnapshot,
)
from backend.app.execution.protocol import OrderSide


class PaperPortfolio:
    """Paper portfolio with optional order/fill recovery after process restart.

    Use one SQLitePaperOrderStore instance for atomic paper order/fill writes
    and recovery. The legacy fill-only journal remains supported.
    """

    def __init__(
        self,
        broker: PaperBroker | None = None,
        book: PositionBook | None = None,
        journal: SQLiteFillJournal | None = None,
        order_store: SQLitePaperOrderStore | None = None,
    ) -> None:
        if broker is not None and order_store is not None:
            raise ValueError("Pass either a broker or an order store, not both")
        self.order_store = order_store
        self.broker = broker or PaperBroker(order_store=order_store)
        self.book = book or PositionBook()
        self.journal = order_store or journal
        if self.journal is not None:
            for fill in self.journal.load_fills():
                self.book.apply_fill(fill)

    def submit(self, symbol: str, side: OrderSide, quantity: int, limit_price: float | None = None) -> PaperOrder:
        return self.broker.submit(symbol, side, quantity, limit_price)

    def fill_order(self, order_id: str, fill_price: float, quantity: int | None = None) -> Position:
        fill = self.broker.fill_order(order_id, fill_price, quantity)
        if self.journal is not None and self.order_store is None:
            self.journal.append(fill)
        return self.book.apply_fill(fill)

    def get_position(self, symbol: str) -> Position:
        return self.book.get(symbol, ExecutionMode.PAPER)

    def snapshot(self) -> PortfolioSnapshot:
        return self.book.snapshot(ExecutionMode.PAPER)

    def list_orders(self) -> list[PaperOrder]:
        return self.broker.list_orders()
