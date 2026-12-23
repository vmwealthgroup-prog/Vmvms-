from decimal import Decimal

import pytest

from backend.app.execution.intent_store import IntentState, SQLiteOrderIntentStore
from backend.app.execution.kotak_order_contract import KotakOrderRequest
from backend.app.execution.kotak_production_adapter import KotakProductionAdapter
from backend.app.execution.live_order_safety import LiveLimitOrder
from backend.app.execution.protocol import OrderSide


class FakeKotakClient:
    def __init__(self, response=None, error=None, orders=None):
        self.response = response or {"stat": "Ok", "data": {"nOrdNo": "KOTAK-123"}}
        self.error = error
        self.orders = orders if orders is not None else []
        self.place_calls = []
        self.report_calls = []

    def place_order(self, **kwargs):
        self.place_calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response

    def order_report(self, order_id=None):
        self.report_calls.append(order_id)
        return {"stat": "Ok", "data": self.orders}


def make_pair(client_order_id="live-test-001"):
    risk_order = LiveLimitOrder(
        client_order_id=client_order_id,
        symbol="RELIANCE",
        exchange="NSE",
        side="BUY",
        quantity=10,
        limit_price=Decimal("250.00"),
        lot_size=1,
        tick_size=Decimal("0.05"),
        max_notional=Decimal("3000"),
    )
    request = KotakOrderRequest(
        exchange_segment="nse_cm",
        product="MIS",
        order_type="L",
        validity="DAY",
        trading_symbol="RELIANCE",
        side=OrderSide.BUY,
        quantity=10,
        price=Decimal("250.00"),
        tag=client_order_id,
    )
    return request, risk_order


def build(tmp_path, client, enabled=False):
    store = SQLiteOrderIntentStore(tmp_path / "kotak-live.sqlite")
    adapter = KotakProductionAdapter(
        client=client, intent_store=store, enabled=enabled
    )
    return adapter, store


def test_adapter_is_disabled_by_default_and_sends_nothing(tmp_path):
    client = FakeKotakClient()
    adapter, _ = build(tmp_path, client)
    request, risk_order = make_pair()
    assert adapter.execution_available is False
    with pytest.raises(RuntimeError, match="disabled"):
        adapter.submit(request=request, risk_order=risk_order)
    assert client.place_calls == []


def test_explicitly_enabled_adapter_submits_one_validated_limit_order(tmp_path):
    client = FakeKotakClient()
    adapter, store = build(tmp_path, client, enabled=True)
    request, risk_order = make_pair()
    result = adapter.submit(request=request, risk_order=risk_order)
    assert result.state == "SUBMITTED"
    assert result.broker_order_id == "KOTAK-123"
    assert client.place_calls[0]["transaction_type"] == "B"
    assert client.place_calls[0]["tag"] == "live-test-001"
    assert store.get("live-test-001").state is IntentState.SUBMITTED


def test_duplicate_intent_never_sends_second_order(tmp_path):
    client = FakeKotakClient()
    adapter, _ = build(tmp_path, client, enabled=True)
    request, risk_order = make_pair()
    first = adapter.submit(request=request, risk_order=risk_order)
    second = adapter.submit(request=request, risk_order=risk_order)
    assert first.state == "SUBMITTED"
    assert second.state == "BLOCKED_DUPLICATE"
    assert len(client.place_calls) == 1


def test_uncertain_sdk_timeout_is_durable_and_blocks_retry(tmp_path):
    client = FakeKotakClient(error=TimeoutError("timeout"))
    adapter, store = build(tmp_path, client, enabled=True)
    request, risk_order = make_pair()
    first = adapter.submit(request=request, risk_order=risk_order)
    second = adapter.submit(request=request, risk_order=risk_order)
    assert first.state == "UNKNOWN"
    assert second.state == "BLOCKED_DUPLICATE"
    assert len(client.place_calls) == 1
    assert store.get("live-test-001").state is IntentState.UNKNOWN


def test_rejected_response_is_recorded(tmp_path):
    client = FakeKotakClient(response={"stat": "Not_Ok", "emsg": "Rejected"})
    adapter, store = build(tmp_path, client, enabled=True)
    request, risk_order = make_pair()
    result = adapter.submit(request=request, risk_order=risk_order)
    assert result.state == "REJECTED"
    assert store.get("live-test-001").state is IntentState.REJECTED


def test_response_without_order_id_is_unknown_not_retryable(tmp_path):
    client = FakeKotakClient(response={"stat": "Ok", "data": {}})
    adapter, store = build(tmp_path, client, enabled=True)
    request, risk_order = make_pair()
    result = adapter.submit(request=request, risk_order=risk_order)
    assert result.state == "UNKNOWN"
    assert store.get("live-test-001").state is IntentState.UNKNOWN


def test_mismatched_risk_record_is_rejected_before_network_call(tmp_path):
    client = FakeKotakClient()
    adapter, _ = build(tmp_path, client, enabled=True)
    request, risk_order = make_pair()
    wrong = LiveLimitOrder(
        client_order_id="live-test-001", symbol="INFY", exchange="NSE",
        side="BUY", quantity=10, limit_price=Decimal("250.00"),
        lot_size=1, tick_size=Decimal("0.05"), max_notional=Decimal("3000"),
    )
    with pytest.raises(ValueError, match="differs"):
        adapter.submit(request=request, risk_order=wrong)
    assert client.place_calls == []


def test_market_orders_are_rejected_by_production_adapter(tmp_path):
    client = FakeKotakClient()
    adapter, _ = build(tmp_path, client, enabled=True)
    request, risk_order = make_pair()
    market = KotakOrderRequest(
        exchange_segment="nse_cm", product="MIS", order_type="MKT",
        validity="DAY", trading_symbol="RELIANCE", side=OrderSide.BUY,
        quantity=10, price="0", tag="live-test-001",
    )
    with pytest.raises(ValueError, match="LIMIT"):
        adapter.submit(request=market, risk_order=risk_order)
    assert client.place_calls == []


def test_order_report_is_read_only_and_validates_response(tmp_path):
    client = FakeKotakClient(orders=[{"nOrdNo": "KOTAK-123"}])
    adapter, _ = build(tmp_path, client, enabled=True)
    assert adapter.order_report() == [{"nOrdNo": "KOTAK-123"}]
    assert client.report_calls == [None]
    with pytest.raises(RuntimeError, match="disabled"):
        disabled, _ = build(tmp_path, client)
        disabled.order_report()



def test_nested_sdk_success_response_is_recognized(tmp_path):
    client = FakeKotakClient(
        response={"data": {"stat": "Ok", "data": [{"nOrdNo": "KOTAK-NESTED"}]}}
    )
    adapter, store = build(tmp_path, client, enabled=True)
    request, risk_order = make_pair()
    result = adapter.submit(request=request, risk_order=risk_order)
    assert result.state == "SUBMITTED"
    assert result.broker_order_id == "KOTAK-NESTED"
    assert store.get("live-test-001").state is IntentState.SUBMITTED
