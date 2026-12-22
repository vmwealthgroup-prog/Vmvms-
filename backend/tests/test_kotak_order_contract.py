import pytest

from backend.app.execution.protocol import OrderSide
from backend.app.execution.kotak_order_contract import (
    KotakOrderAdapter,
    KotakOrderRequest,
)


def request(**overrides):
    values = {
        "exchange_segment": "nse_cm",
        "product": "MIS",
        "order_type": "L",
        "validity": "DAY",
        "trading_symbol": "RELIANCE-EQ",
        "side": OrderSide.BUY,
        "quantity": 10,
        "price": "1250.50",
    }
    values.update(overrides)
    return KotakOrderRequest(**values)


def test_limit_buy_maps_to_documented_neoapi_payload():
    payload = request().to_sdk_kwargs()
    assert payload == {
        "exchange_segment": "nse_cm",
        "product": "MIS",
        "price": "1250.50",
        "order_type": "L",
        "quantity": "10",
        "validity": "DAY",
        "trading_symbol": "RELIANCE-EQ",
        "transaction_type": "B",
        "amo": "NO",
        "disclosed_quantity": "0",
        "trigger_price": "0",
    }


def test_market_sell_uses_zero_price_and_sell_transaction_code():
    payload = request(order_type="MKT", side=OrderSide.SELL, price="0").to_sdk_kwargs()
    assert payload["price"] == "0"
    assert payload["transaction_type"] == "S"


def test_stop_orders_require_positive_trigger_price():
    with pytest.raises(ValueError, match="trigger price"):
        request(order_type="SL-M", price="0", trigger_price="0")


@pytest.mark.parametrize("quantity", [0, -1, True, 1.5])
def test_quantity_must_be_positive_integer(quantity):
    with pytest.raises(ValueError, match="positive integer"):
        request(quantity=quantity)


def test_rejects_unsupported_segment_and_invalid_commodity_combinations():
    with pytest.raises(ValueError, match="exchange segment"):
        request(exchange_segment="cde_fo")
    with pytest.raises(ValueError, match="MIS or NRML"):
        request(exchange_segment="nse_com", product="CNC")
    with pytest.raises(ValueError, match="do not support SL-M"):
        request(exchange_segment="nse_com", order_type="SL-M", price="10", trigger_price="9")


def test_mcx_rejects_ioc_validity():
    with pytest.raises(ValueError, match="DAY validity"):
        request(exchange_segment="mcx_fo", validity="IOC")


def test_adapter_prepares_payload_but_never_calls_live_sdk():
    class FakeKotakClient:
        called = False

        def place_order(self, **kwargs):
            self.called = True
            return {"stat": "Ok", "nOrdNo": "SHOULD_NOT_EXIST"}

        def order_report(self, **kwargs):
            self.called = True
            return []

    client = FakeKotakClient()
    adapter = KotakOrderAdapter(client, enabled=True)
    assert adapter.execution_available is False
    assert adapter.prepare(request())["trading_symbol"] == "RELIANCE-EQ"
    with pytest.raises(RuntimeError, match="validated but not sent"):
        adapter.submit(request())
    assert client.called is False


def test_order_book_is_fail_closed():
    adapter = KotakOrderAdapter()
    with pytest.raises(RuntimeError, match="not enabled"):
        adapter.list_orders()
