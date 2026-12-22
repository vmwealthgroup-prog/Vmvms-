"""Integrity checks for durable paper orders and confirmed fills."""
from dataclasses import dataclass
from math import isfinite

from backend.app.execution.models import OrderStatus
from backend.app.execution.positions import ExecutionFill, ExecutionMode
from backend.app.execution.protocol import OrderSide


@dataclass(frozen=True, slots=True)
class ReconciliationIssue:
    code: str
    message: str
    order_id: str | None = None


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    checked_orders: int
    checked_fills: int
    issues: tuple[ReconciliationIssue, ...]

    @property
    def healthy(self) -> bool:
        return not self.issues


def reconcile_paper_state(orders: list[object], fills: list[ExecutionFill]) -> ReconciliationReport:
    """Compare persisted order lifecycle fields with the immutable fill journal."""
    issues: list[ReconciliationIssue] = []
    by_order: dict[str, object] = {}
    totals: dict[str, int] = {}
    values: dict[str, float] = {}
    fill_ids: set[str] = set()

    for order in orders:
        order_id = getattr(order, "order_id", None)
        if not isinstance(order_id, str) or not order_id.strip():
            issues.append(ReconciliationIssue("invalid_order", "Persisted order has an invalid order ID"))
            continue
        if order_id in by_order:
            issues.append(ReconciliationIssue("duplicate_order", "Duplicate persisted order ID", order_id))
            continue
        by_order[order_id] = order

        quantity = getattr(order, "quantity", None)
        filled_quantity = getattr(order, "filled_quantity", None)
        symbol = getattr(order, "symbol", None)
        side = getattr(order, "side", None)
        status = getattr(order, "status", None)
        valid_quantity = (
            isinstance(quantity, int) and not isinstance(quantity, bool) and quantity > 0
        )
        valid_filled = (
            isinstance(filled_quantity, int)
            and not isinstance(filled_quantity, bool)
            and filled_quantity >= 0
        )
        if (
            not isinstance(symbol, str) or not symbol.strip()
            or not isinstance(side, OrderSide)
            or not isinstance(status, OrderStatus)
            or not valid_quantity or not valid_filled
        ):
            issues.append(ReconciliationIssue(
                "invalid_order", "Persisted order has invalid identity, status, or quantities", order_id
            ))
            continue
        if filled_quantity > quantity:
            issues.append(ReconciliationIssue("order_overfilled", "Persisted filled quantity exceeds order quantity", order_id))

    for fill in fills:
        fill_id = getattr(fill, "fill_id", None)
        order_id = getattr(fill, "order_id", None)
        if not isinstance(fill_id, str) or not fill_id.strip():
            issues.append(ReconciliationIssue("invalid_fill", "Journal fill has an invalid fill ID", order_id if isinstance(order_id, str) else None))
        elif fill_id in fill_ids:
            issues.append(ReconciliationIssue("duplicate_fill", "Duplicate fill ID in journal", order_id))
        fill_ids.add(fill_id)
        order = by_order.get(order_id) if isinstance(order_id, str) else None
        if order is None:
            issues.append(ReconciliationIssue("orphan_fill", "Journal fill has no persisted paper order", order_id if isinstance(order_id, str) else None))
            continue
        if not isinstance(getattr(order, "status", None), OrderStatus):
            continue
        if fill.execution_mode is not ExecutionMode.PAPER:
            issues.append(ReconciliationIssue("non_paper_fill", "Paper order journal contains a non-paper fill", fill.order_id))
        if fill.symbol != order.symbol or fill.side is not order.side:
            issues.append(ReconciliationIssue("fill_identity_mismatch", "Fill symbol or side does not match its order", fill.order_id))
        if (
            isinstance(fill.quantity, bool)
            or not isinstance(fill.quantity, int)
            or fill.quantity <= 0
            or not isinstance(fill.price, (int, float))
            or isinstance(fill.price, bool)
            or not isfinite(fill.price)
            or fill.price <= 0
            or not isinstance(fill.multiplier, (int, float))
            or isinstance(fill.multiplier, bool)
            or not isfinite(fill.multiplier)
            or fill.multiplier <= 0
        ):
            issues.append(ReconciliationIssue("invalid_fill", "Journal fill has invalid quantity or price", fill.order_id))
            continue
        totals[fill.order_id] = totals.get(fill.order_id, 0) + fill.quantity
        values[fill.order_id] = values.get(fill.order_id, 0.0) + fill.quantity * fill.price

    for order_id, order in by_order.items():
        quantity = getattr(order, "quantity", None)
        filled_quantity = getattr(order, "filled_quantity", None)
        status = getattr(order, "status", None)
        if (
            not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0
            or not isinstance(filled_quantity, int) or isinstance(filled_quantity, bool)
            or filled_quantity < 0 or not isinstance(status, OrderStatus)
        ):
            continue
        filled = totals.get(order_id, 0)
        if filled != filled_quantity:
            issues.append(ReconciliationIssue(
                "fill_quantity_mismatch",
                f"Order says {filled_quantity} filled but journal totals {filled}",
                order_id,
            ))
        if filled > quantity:
            issues.append(ReconciliationIssue("journal_overfill", "Journal fills exceed order quantity", order_id))
        expected_status = (
            OrderStatus.PENDING if filled == 0
            else OrderStatus.FILLED if filled == quantity
            else OrderStatus.PARTIALLY_FILLED
        )
        status_is_consistent = (
            status is expected_status
            if status in {OrderStatus.PENDING, OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED}
            else filled < quantity
        )
        if not status_is_consistent:
            issues.append(ReconciliationIssue(
                "order_status_mismatch",
                f"Order status {status.value} conflicts with journal fill quantity {filled}",
                order_id,
            ))
        actual_average = getattr(order, "average_fill_price", None)
        if filled == 0:
            if actual_average is not None:
                issues.append(ReconciliationIssue("average_price_mismatch", "Unfilled order has an average fill price", order_id))
        else:
            expected_average = values.get(order_id, 0.0) / filled
            if (
                not isinstance(actual_average, (int, float))
                or isinstance(actual_average, bool)
                or not isfinite(actual_average)
                or abs(actual_average - expected_average) > 1e-8
            ):
                issues.append(ReconciliationIssue(
                    "average_price_mismatch",
                    "Persisted average fill price does not match journal fills",
                    order_id,
                ))

    return ReconciliationReport(len(orders), len(fills), tuple(issues))
