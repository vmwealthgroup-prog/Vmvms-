from types import SimpleNamespace
import pytest
from backend.app.market_data.sfeed import normalize_sfeed_tick

def make_message(**overrides):
    values = dict(
        exchange_segment="nse_cm",
        instrument_token="2885",
        trading_symbol="RELIANCE-EQ",
        last_update_time="2026-12-21T09:15:01+05:30",
        last_traded_price=100,
        volume_traded_today=100,
    )
    values.update(overrides)
    return SimpleNamespace(**values)

def test_malformed_price_is_rejected_as_value_error():
    with pytest.raises(ValueError, match="malformed"):
        normalize_sfeed_tick(make_message(last_traded_price="not-a-price"))

def test_malformed_volume_is_rejected_as_value_error():
    with pytest.raises(ValueError, match="malformed"):
        normalize_sfeed_tick(make_message(volume_traded_today=object()))

def test_out_of_range_timestamp_is_rejected_as_value_error():
    with pytest.raises(ValueError, match="timestamp"):
        normalize_sfeed_tick(make_message(last_update_time=1e300))
