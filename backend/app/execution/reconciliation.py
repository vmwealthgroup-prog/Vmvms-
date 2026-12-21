"""Integrity checks for durable paper orders and confirmed fills."""
from dataclasses import dataclass
from math import isfinite

from backend.app.execution.models import OrderStatus
from backend.app.execution.positions import ExecutionFill, ExecutionMode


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
        order_id = order.order_id
        if order_id in by_order:
            issues.append(ReconciliationIssue("duplicate_order", "Duplicate persisted order ID", order_id))
            continue
        by_order[order_id] = order
        if not order.symbol or order.quantity <= 0 or order.filled_quantity < 0:
            issues.append(ReconciliationIssue("invalid_order", "Persisted order has invalid identity or quantities", order_id))
        if order.filled_quantity > order.quantity:
            issues.append(ReconciliationIssue("order_overfilled", "Persisted filled quantity exceeds order quantity", order_id))

    for fill in fills:
        if fill.fill_id in fill_ids:
            issues.append(ReconciliationIssue("duplicate_fill", "Duplicate fill ID in journal", fill.order_id))
        fill_ids.add(fill.fill_id)
        order = by_order.get(fill.order_id)
        if order is None:
            issues.append(ReconciliationIssue("orphan_fill", "Journal fill has no persisted paper order", fill.order_id))
            continue
        if fill.execution_mode is not ExecutionMode.PAPER:
            issues.append(ReconciliationIssue("non_paper_fill", "Paper order journal contains a non-paper fill", fill.order_id))
        if fill.symbol != order.symbol or fill.side is not order.side:
            issues.append(ReconciliationIssue("fill_identity_mismatch", "Fill symbol or side does not match its order", fill.order_id))
        if (
            isinstance(fill.quantity, bool)
            or not isinstance(fill.quantity, int)
            or fill.quantity <= 0
            or not isfinite(fill.price)
            or fill.price <= 0
            or not isfinite(fill.multiplier)
            or fill.multiplier <= 0
        ):
            issues.append(ReconciliationIssue("invalid_fill", "Journal fill has invalid quantity or price", fill.order_id))
        totals[fill.order_id] = totals.get(fill.order_id, 0) + fill.quantity
        values[fill.order_id] = values.get(fill.order_id, 0.0) + fill.quantity * fill.price

    for order_id, order in by_order.items():
        filled = totals.get(order_id, 0)
        if filled != order.filled_quantity:
            issues.append(ReconciliationIssue(
                "fill_quantity_mismatch",
                f"Order says {order.filled_quantity} filled but journal totals {filled}",
                order_id,
            ))
        if filled > order.quantity:
            issues.append(ReconciliationIssue("journal_overfill", "Journal fills exceed order quantity", order_id))
        expected_status = (
            OrderStatus.PENDING if filled == 0
            else OrderStatus.FILLED if filled == order.quantity
            else OrderStatus.PARTIALLY_FILLED
        )
        if order.status in {OrderStatus.PENDING, OrderStatus.PARTIALLY_FILLED, OrderStatus.FILLED}:
            if order.status is not expected_status:
                issues.append(ReconciliationIssue(
                    "order_status_mismatch",
                    f"Order status {order.status.value} conflicts with journal fills (expected {expected_status.value})",
                    order_id,
                ))
        if filled == 0:
            if order.average_fill_price is not None:
                issues.append(ReconciliationIssue("average_price_mismatch", "Unfilled order has an average fill price", order_id))
        elif filled > 0:
            expected_average = values[order_id] / filled
            actual_average = order.average_fill_price
            if (
                actual_average is None
                or not isfinite(actual_average)
                or abs(actual_average - expected_average) > 1e-8
            ):
                issues.append(ReconciliationIssue(
                    "average_price_mismatch",
                    "Persisted average fill price does not match journal fills",
                    order_id,
                ))

    return ReconciliationReport(len(orders), len(fills), tuple(issues))
