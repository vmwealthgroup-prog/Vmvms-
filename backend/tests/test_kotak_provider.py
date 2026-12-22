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

def test_historical_excludes_the_current_unfinished_five_minute_bar():
    from datetime import datetime, timezone

    fake = FakeKotak()
    candles = KotakNeoMarketData(fake).fetch_historical_5m(
        exchange_segment="nse_cm", instrument_token="1333",
        from_date=date(2026, 12, 18), to_date=date(2026, 12, 18),
        symbol="HDFCBANK",
        as_of=datetime.fromisoformat("2026-12-18T09:22:00+05:30"),
    )
    assert len(candles) == 1
    assert candles[0].timestamp == datetime.fromisoformat("2026-12-18T09:15:00+05:30")
    assert candles[0].complete is True


def test_historical_rejects_naive_as_of_timestamp():
    from datetime import datetime

    with pytest.raises(ValueError, match="timezone-aware"):
        KotakNeoMarketData(FakeKotak()).fetch_historical_5m(
            exchange_segment="nse_cm", instrument_token="1333",
            from_date=date(2026, 12, 18), to_date=date(2026, 12, 18),
            symbol="HDFCBANK", as_of=datetime(2026, 12, 18, 9, 22),
        )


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


def test_normalize_quote_maps_top_of_book_and_does_not_invent_rvol():
    row = {
        "exchange_token": "1333", "exchange": "nse_cm",
        "display_symbol": "HDFCBANK-EQ", "lstup_time": "1797830100",
        "ltp": "801.60", "last_volume": "1000", "avg_cost": "800.00",
        "per_change": "1.25",
        "depth": {
            "buy": [{"price": "801.50", "quantity": "10", "orders": "1"}],
            "sell": [{"price": "801.70", "quantity": "12", "orders": "2"}],
        },
    }
    quote = KotakNeoMarketData.normalize_quote(row)
    assert quote["bid"] == 801.5
    assert quote["ask"] == 801.7
    assert quote["daily_move_pct"] == 1.25
    assert quote["session_traded_value"] == 800000
    assert quote["rvol"] is None
    assert quote["average_turnover"] is None
    assert quote["quality_ready"] is False
    assert "rvol" in quote["missing_quality_fields"]


def test_normalize_quote_fails_closed_on_invalid_identity_depth_and_ltp():
    with pytest.raises(ValueError, match="identity"):
        KotakNeoMarketData.normalize_quote({"ltp": "10"})
    with pytest.raises(ValueError, match="LTP"):
        KotakNeoMarketData.normalize_quote({
            "exchange_token": "1", "exchange": "nse_cm", "ltp": "0"
        })
    with pytest.raises(ValueError, match="depth"):
        KotakNeoMarketData.normalize_quote({
            "exchange_token": "1", "exchange": "nse_cm", "ltp": "10",
            "depth": {"buy": ["bad"]},
        })


def test_fetch_normalized_quotes_uses_real_sdk_quote_response():
    fake = FakeKotak()
    fake.quotes = lambda **kwargs: [{
        "exchange_token": "1", "exchange": "nse_cm", "ltp": "10",
        "depth": {"buy": [{"price": "9.9"}], "sell": [{"price": "10.1"}]},
    }]
    result = KotakNeoMarketData(fake).fetch_normalized_quotes([
        {"instrument_token": "1", "exchange_segment": "nse_cm"}
    ])
    assert result[0]["bid"] == 9.9
    assert result[0]["ask"] == 10.1



def test_scrip_master_download_streams_with_size_limit_and_atomic_replace(monkeypatch, tmp_path):
    from contextlib import contextmanager
    from types import SimpleNamespace
    import httpx

    class Response:
        url = "https://lapi.kotaksecurities.com/master.csv"
        headers = {"content-length": "6"}
        status_code = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def raise_for_status(self):
            pass
        def iter_bytes(self, chunk_size):
            assert chunk_size == 64 * 1024
            yield b"abc"
            yield b"def"

    monkeypatch.setattr(httpx, "stream", lambda *args, **kwargs: Response())
    target = tmp_path / "master.csv"
    result = KotakNeoMarketData.download_scrip_master(
        "https://lapi.kotaksecurities.com/master.csv", target)
    assert result == target
    assert target.read_bytes() == b"abcdef"
    assert not (tmp_path / "master.csv.part").exists()


def test_scrip_master_download_rejects_redirect_to_untrusted_host(monkeypatch, tmp_path):
    import httpx

    class Response:
        url = "https://lapi.kotaksecurities.com/master.csv"
        headers = {}
        status_code = 302
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def raise_for_status(self):
            pass
        def iter_bytes(self, chunk_size):
            yield b"bad"

    monkeypatch.setattr(httpx, "stream", lambda *args, **kwargs: Response())
    target = tmp_path / "master.csv"
    with pytest.raises(ValueError, match="redirect"):
        KotakNeoMarketData.download_scrip_master(
            "https://lapi.kotaksecurities.com/master.csv", target)
    assert not target.exists()
    assert not (tmp_path / "master.csv.part").exists()


def test_scrip_master_download_rejects_oversized_stream(monkeypatch, tmp_path):
    import httpx

    class Response:
        url = "https://lapi.kotaksecurities.com/master.csv"
        headers = {}
        status_code = 200
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def raise_for_status(self):
            pass
        def iter_bytes(self, chunk_size):
            yield b"x" * (KotakNeoMarketData.MAX_SCRIP_MASTER_BYTES + 1)

    monkeypatch.setattr(httpx, "stream", lambda *args, **kwargs: Response())
    target = tmp_path / "master.csv"
    with pytest.raises(ValueError, match="size limit"):
        KotakNeoMarketData.download_scrip_master(
            "https://lapi.kotaksecurities.com/master.csv", target)
    assert not target.exists()
    assert not (tmp_path / "master.csv.part").exists()
