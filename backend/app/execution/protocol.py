from typing import Protocol, runtime_checkable

from backend.app.execution.paper_broker import OrderSide


@runtime_checkable
class ExecutionAdapter(Protocol):
    """Common order interface for paper and broker execution adapters.

    Implementations must enforce their own safety gates. Strategy and risk
    code should depend on this interface, never on a broker SDK directly.
    """

    @property
    def entries_paused(self) -> bool: ...

    def pause_entries(self) -> None: ...

    def resume_entries(self) -> None: ...

    def submit(
        self, symbol: str, side: OrderSide, quantity: int,
        limit_price: float | None = None,
    ): ...

    def list_orders(self) -> list: ...
