from datetime import date
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest

from backend.app.market_data.nse_bhavcopy_downloader import (
    MAX_DATE_RANGE_DAYS,
    NSEBhavcopyDownloader,
    nse_bhavcopy_url,
    parse_bhavcopy_archive,
    parse_bhavcopy_archive_universe,
)

CSV = (
    "TradDt,TckrSymb,SctySrs,TtlTradgVol,TtlTrfVal,FinInstrmTp\n"
    "2026-12-18,ABC,EQ,1000,125000,STK\n"
    "2026-12-18,XYZ,EQ,2000,250000,STK\n"
)


def archive(content=CSV.encode()):
    stream = BytesIO()
    with ZipFile(stream, "w") as zipped:
        zipped.writestr("BhavCopy.csv", content)
    return stream.getvalue()


def test_nse_archive_url_uses_expected_daily_date_format():
    assert nse_bhavcopy_url(date(2026, 12, 18)).endswith("20261218_F_0000.csv.zip")


def test_archive_parser_reads_csv_without_extracting_files():
    rows = parse_bhavcopy_archive(archive(), symbol="ABC")
    assert len(rows) == 1
    assert rows[0].traded_value == 125000


def test_archive_parser_rejects_invalid_zip_and_multiple_members():
    with pytest.raises(ValueError, match="valid ZIP"):
        parse_bhavcopy_archive(b"not a zip", symbol="ABC")
    stream = BytesIO()
    with ZipFile(stream, "w") as zipped:
        zipped.writestr("a.csv", CSV)
        zipped.writestr("b.csv", CSV)
    with pytest.raises(ValueError, match="exactly one"):
        parse_bhavcopy_archive(stream.getvalue(), symbol="ABC")


def test_downloader_bounds_date_range_and_skips_missing_non_trading_days():
    calls = []
    def handler(request):
        calls.append(request.url.path)
        if "20261218" in request.url.path:
            return httpx.Response(200, content=archive())
        return httpx.Response(404)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    downloader = NSEBhavcopyDownloader(client=client)
    rows = downloader.fetch_range(date(2026, 12, 18), date(2026, 12, 19), symbol="ABC")
    assert len(rows) == 1
    assert len(calls) == 2
    with pytest.raises(ValueError, match="cannot exceed"):
        downloader.fetch_range(
            date(2026, 1, 1),
            date.fromordinal(date(2026, 1, 1).toordinal() + MAX_DATE_RANGE_DAYS),
            symbol="ABC",
        )
    downloader.close()
    client.close()


def test_downloader_surfaces_nse_rate_limit_without_retrying():
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(429)
    ))
    downloader = NSEBhavcopyDownloader(client=client)
    with pytest.raises(RuntimeError, match="rate-limited"):
        downloader.fetch_day(date(2026, 12, 18), symbol="ABC")
    client.close()


def test_archive_parser_rejects_non_csv_member():
    stream = BytesIO()
    with ZipFile(stream, "w") as zipped:
        zipped.writestr("payload.txt", CSV)
    with pytest.raises(ValueError, match="must be a CSV"):
        parse_bhavcopy_archive(stream.getvalue(), symbol="ABC")


def test_downloader_stops_when_stream_exceeds_archive_limit(monkeypatch):
    from backend.app.market_data import nse_bhavcopy_downloader as module

    monkeypatch.setattr(module, "MAX_ARCHIVE_BYTES", 8)
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=b"x" * 32)
    ))
    downloader = NSEBhavcopyDownloader(client=client)
    with pytest.raises(ValueError, match="exceeds the size limit"):
        downloader.fetch_day(date(2026, 12, 18), symbol="ABC")
    client.close()


def test_universe_archive_parser_returns_every_symbol_in_one_pass():
    grouped = parse_bhavcopy_archive_universe(archive())
    assert set(grouped) == {"ABC", "XYZ"}


def test_fetch_day_universe_downloads_one_archive_for_all_symbols():
    calls = []
    client = httpx.Client(transport=httpx.MockTransport(
        lambda request: (calls.append(request.url.path) or httpx.Response(200, content=archive()))
    ))
    downloader = NSEBhavcopyDownloader(client=client)
    grouped = downloader.fetch_day_universe(date(2026, 12, 18))
    assert set(grouped) == {"ABC", "XYZ"}
    assert len(calls) == 1
    client.close()
