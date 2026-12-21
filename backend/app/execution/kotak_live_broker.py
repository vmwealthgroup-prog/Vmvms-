from backend.app.execution.protocol import OrderSide


class KotakLiveBroker:
    """Fail-closed Kotak execution adapter scaffold.

    This deliberately contains no Kotak order-placement SDK calls. It exists
    so the shared execution interface and integration boundary are designed
    now, while real-money execution remains unavailable and requires a
    separately reviewed, explicitly approved implementation.
    """

    def __init__(self, *, enabled: bool = False, human_approved: bool = False):
        # Configuration flags alone never authorize real-money execution.
        self._enabled = enabled
        self._human_approved = human_approved
        self._entries_paused = True

    @property
    def entries_paused(self) -> bool:
        return self._entries_paused

    @property
    def execution_available(self) -> bool:
        # Hard lock: no live order implementation exists in this release.
        return False

    def pause_entries(self) -> None:
        self._entries_paused = True

    def resume_entries(self) -> None:
        raise RuntimeError("Kotak live execution is locked; explicit approval and implementation are required")

    def submit(
        self, symbol: str, side: OrderSide, quantity: int,
        limit_price: float | None = None,
    ):
        raise RuntimeError("Kotak live order submission is disabled; no live orders can be placed")

    def list_orders(self) -> list:
        # No broker order history is queried by this scaffold.
        return []
