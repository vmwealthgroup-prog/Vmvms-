"""Paper-only façade joining durable broker orders, fills and positions."""
from backend.app.execution.journal import SQLiteFillJournal, SQLitePaperOrderStore
from backend.app.execution.paper_broker import PaperBroker, PaperOrder
from backend.app.execution.positions import (
    ExecutionMode, Position, PositionBook, PortfolioSnapshot,
)
from backend.app.execution.protocol import OrderSide
from backend.app.execution.reconciliation import (
    ReconciliationReport, reconcile_paper_state,
)


class PaperPortfolio:
    """Paper portfolio with optional order/fill recovery after process restart.

    Durable order stores are reconciled before fills are replayed. Any integrity
    issue fails initialization closed; the caller must inspect and repair state.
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
        self.reconciliation_report: ReconciliationReport | None = None
        if isinstance(self.journal, SQLitePaperOrderStore):
            # Validate the same broker+store composition used by the API, not
            # only the convenience order_store constructor path.
            self.reconciliation_report = reconcile_paper_state(
                self.broker.list_orders(), self.journal.load_fills()
            )
            if not self.reconciliation_report.healthy:
                self.broker.pause_entries()
                details = "; ".join(
                    f"{issue.code}: {issue.message}"
                    for issue in self.reconciliation_report.issues
                )
                raise RuntimeError(
                    "Paper state reconciliation failed; entries were paused. "
                    + details
                )
        if self.journal is not None:
            for fill in self.journal.load_fills():
                self.book.apply_fill(fill)

    def submit(
        self, symbol: str, side: OrderSide, quantity: int,
        limit_price: float | None = None,
    ) -> PaperOrder:
        return self.broker.submit(symbol, side, quantity, limit_price)

    def submit_exit(
        self, symbol: str, side: OrderSide, quantity: int,
        limit_price: float | None = None,
    ) -> PaperOrder:
        """Submit an exit only when its side and size reduce the current position."""
        position = self.get_position(symbol)
        if position.signed_quantity == 0:
            raise ValueError("Cannot exit a flat paper position")
        expected_side = OrderSide.SELL if position.signed_quantity > 0 else OrderSide.BUY
        if side is not expected_side:
            raise ValueError("Paper exit side must reduce the current position")
        if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < 1:
            raise ValueError("Exit quantity must be a positive integer")
        if quantity > position.quantity:
            raise ValueError("Exit quantity cannot exceed the open position")
        return self.broker.submit_exit(symbol, side, quantity, limit_price)

    def fill_order(
        self, order_id: str, fill_price: float, quantity: int | None = None,
    ) -> Position:
        fill = self.broker.fill_order(order_id, fill_price, quantity)
        if self.journal is not None and self.order_store is None:
            self.journal.append(fill)
        return self.book.apply_fill(fill)

    def cancel_order(self, order_id: str) -> PaperOrder:
        return self.broker.cancel_order(order_id)

    def get_position(self, symbol: str) -> Position:
        return self.book.get(symbol, ExecutionMode.PAPER)

    def snapshot(self) -> PortfolioSnapshot:
        return self.book.snapshot(ExecutionMode.PAPER)

    def list_orders(self) -> list[PaperOrder]:
        return self.broker.list_orders()
