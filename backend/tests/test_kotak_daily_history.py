from datetime import date

import pytest

from backend.app.market_data.kotak_provider import KotakNeoMarketData


class DailyFakeKotak:
    def __init__(self, rows=None):
        self.args = None
        self.rows = rows if rows is not None else [
            ["2026-12-17T00:00:00+0530", 100, 105, 98, 103, 100000, None],
            ["2026-12-18T00:00:00+0530", 103, 108, 101, 106, 120000, None],
        ]

    def historical_data(self, **kwargs):
        self.args = kwargs
        return {"status": "success", "data": {"candles": self.rows}}


def test_kotak_daily_history_uses_documented_daily_interval_and_preserves_volume():
    client = DailyFakeKotak()
    result = KotakNeoMarketData(client).fetch_historical_daily(
        exchange_segment="nse_cm", instrument_token="1333",
        from_date=date(2026, 12, 17), to_date=date(2026, 12, 18),
        symbol="HDFCBANK-EQ",
    )
    assert client.args["interval"] == "D"
    assert client.args["neosymbol"] == "nse_cm|1333"
    assert len(result) == 2
    assert result[-1].volume == 120000
    assert result[-1].close == 106


def test_kotak_daily_history_rejects_ranges_over_180_days():
    with pytest.raises(ValueError, match="180 days"):
        KotakNeoMarketData(DailyFakeKotak()).fetch_historical_daily(
            exchange_segment="nse_cm", instrument_token="1333",
            from_date=date(2026, 1, 1), to_date=date(2026, 7, 2),
            symbol="HDFCBANK-EQ",
        )


def test_kotak_daily_history_rejects_bad_ohlcv_rows():
    client = DailyFakeKotak([[
        "2026-12-17T00:00:00+0530", 100, 95, 98, 103, 100000, None
    ]])
    with pytest.raises(ValueError, match="inconsistent"):
        KotakNeoMarketData(client).fetch_historical_daily(
            exchange_segment="nse_cm", instrument_token="1333",
            from_date=date(2026, 12, 17), to_date=date(2026, 12, 17),
            symbol="HDFCBANK-EQ",
        )
