from datetime import date
import pytest
from backend.app.market_data.kotak_provider import KotakNeoMarketData

class FakeKotak:
    def __init__(self):
        self.history_args = None
        self.quote_batches = []
    def historical_data(self, **kwargs):
        self.history_args = kwargs
        return {"status": "success", "data": {"candles": [
            ["2026-12-18T09:15:00+0530", 100, 102, 99, 101, 5000, None],
            ["2026-12-18T09:20:00+0530", 101, 103, 100, 102, 6000, None],
        ]}}
    def quotes(self, **kwargs):
        self.quote_batches.append(kwargs)
        return [{"ltp": 100}]
    def scrip_master(self):
        return {"filesPaths": ["https://lapi.kotaksecurities.com/wso2-scripmaster/v1/prod/2026-12-18/transformed/nse_fo.csv"]}

def test_historical_5m_maps_kotak_rows_to_completed_candles():
    fake = FakeKotak()
    candles = KotakNeoMarketData(fake).fetch_historical_5m(
        exchange_segment="nse_cm", instrument_token="1333",
        from_date=date(2026, 12, 18), to_date=date(2026, 12, 18), symbol="HDFCBANK")
    assert len(candles) == 2
    assert candles[0].timeframe == "5m"
    assert candles[0].close == 101
    assert fake.history_args["neosymbol"] == "nse_cm|1333"
    assert fake.history_args["interval"] == "5min"

def test_historical_rejects_ranges_over_kotak_limit():
    with pytest.raises(ValueError, match="30 days"):
        KotakNeoMarketData(FakeKotak()).fetch_historical_5m(
            exchange_segment="nse_cm", instrument_token="1333",
            from_date=date(2026, 1, 1), to_date=date(2026, 2, 2), symbol="X")

def test_quotes_split_into_batches_of_fifty():
    fake = FakeKotak()
    items = [{"instrument_token": str(i), "exchange_segment": "nse_cm"} for i in range(51)]
    result = KotakNeoMarketData(fake).fetch_quotes(items)
    assert len(result) == 2
    assert [len(x["instrument_tokens"]) for x in fake.quote_batches] == [50, 1]

def test_scrip_master_paths_are_returned_from_kotak():
    assert KotakNeoMarketData(FakeKotak()).scrip_master_urls()[0].endswith("/nse_fo.csv")

def test_scrip_master_download_rejects_non_kotak_host():
    with pytest.raises(ValueError, match="official Kotak"):
        KotakNeoMarketData.download_scrip_master("https://example.com/master.csv", "/tmp/master.csv")
