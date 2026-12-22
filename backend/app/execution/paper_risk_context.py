"""Build paper order risk context from trusted local state only."""

from __future__ import annotations

from math import isfinite
from datetime import datetime

from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.risk_ledger import SQLitePaperRiskLedger
from backend.app.strategy.risk import RiskContext


class PaperRiskContextProvider:
    """Read durable P&L and current paper positions immediately before an order.

    Starting equity must come from trusted application configuration. It is
    never accepted from a dashboard order request. A paused broker is treated
    as an active kill switch, including reconciliation pauses.
    """

    def __init__(
        self,
        *,
        risk_ledger: SQLitePaperRiskLedger,
        portfolio: PaperPortfolio,
        start_of_day_equity: float,
    ) -> None:
        if not isinstance(risk_ledger, SQLitePaperRiskLedger):
            raise ValueError("A durable paper risk ledger is required")
        if not isinstance(portfolio, PaperPortfolio):
            raise ValueError("A reconciled paper portfolio is required")
        if (
            isinstance(start_of_day_equity, bool)
            or not isinstance(start_of_day_equity, (int, float))
            or not isfinite(start_of_day_equity)
            or start_of_day_equity <= 0
        ):
            raise ValueError("Trusted start-of-day equity must be finite and positive")
        if portfolio.reconciliation_report is not None and not portfolio.reconciliation_report.healthy:
            raise RuntimeError("Paper portfolio reconciliation is unhealthy")
        self._risk_ledger = risk_ledger
        self._portfolio = portfolio
        self._start_of_day_equity = float(start_of_day_equity)

    def build(self, *, symbol: str, as_of: datetime | None = None) -> RiskContext:
        if not isinstance(symbol, str) or not symbol.strip():
            raise ValueError("A trading symbol is required")

        # Any ledger, database, or portfolio error propagates and blocks entry.
        snapshot = self._portfolio.snapshot()
        positions = snapshot.positions
        normalized_symbol = symbol.strip().upper()
        return self._risk_ledger.build_risk_context(
            start_of_day_equity=self._start_of_day_equity,
            unrealized_pnl=snapshot.unrealized_pnl,
            open_positions=len(positions),
            kill_switch_active=self._portfolio.broker.entries_paused,
            already_holding_symbol=any(
                position.symbol.strip().upper() == normalized_symbol
                for position in positions
            ),
            as_of=as_of,
        )
