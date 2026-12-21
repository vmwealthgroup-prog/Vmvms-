from backend.app.execution.paper_portfolio import PaperPortfolio
from backend.app.execution.protocol import OrderSide


def test_paper_portfolio_connects_order_fill_and_position_automatically():
    portfolio = PaperPortfolio()
    order = portfolio.submit("RELIANCE", OrderSide.BUY, 5, limit_price=100)
    assert portfolio.get_position("RELIANCE").quantity == 0

    partial = portfolio.fill_order(order.order_id, 101, quantity=2)
    assert partial.signed_quantity == 2
    assert portfolio.list_orders()[0].remaining_quantity == 3

    completed = portfolio.fill_order(order.order_id, 103, quantity=3)
    assert completed.signed_quantity == 5
    assert completed.average_price == 102.2
    assert portfolio.list_orders()[0].status == "FILLED"
    assert portfolio.snapshot().unrealized_pnl == 0


def test_paper_portfolio_realizes_pnl_on_exit():
    portfolio = PaperPortfolio()
    entry = portfolio.submit("RELIANCE", OrderSide.BUY, 5)
    portfolio.fill_order(entry.order_id, 100)
    exit_order = portfolio.submit("RELIANCE", OrderSide.SELL, 2)
    position = portfolio.fill_order(exit_order.order_id, 110)
    assert position.signed_quantity == 3
    assert position.realized_pnl == 20
