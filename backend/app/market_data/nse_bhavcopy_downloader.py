"""Bounded, read-only downloader for NSE CM UDiFF daily bhavcopy archives.

The archive URL convention is isolated in one function so it can be updated if
NSE changes its publishing path. Downloads are size-limited and ZIP members are
never extracted to the filesystem.
"""
from __future__ import annotations

from datetime import date
from io import BytesIO
from zipfile import BadZipFile, ZipFile
import httpx

from backend.app.market_data.nse_bhavcopy import NSEEquityTurnover, parse_nse_cm_bhavcopy

NSE_BHAVCOPY_URL = (
    "https://nsearchives.nseindia.com/content/cm/"
    "BhavCopy_NSE_CM_0_0_0_{yyyymmdd}_F_0000.csv.zip"
)
MAX_ARCHIVE_BYTES = 20 * 1024 * 1024
MAX_CSV_BYTES = 50 * 1024 * 1024
MAX_DATE_RANGE_DAYS = 31
REQUEST_TIMEOUT_SECONDS = 12.0


def nse_bhavcopy_url(trade_date: date) -> str:
    if not isinstance(trade_date, date):
        raise ValueError("trade_date must be a date")
    return NSE_BHAVCOPY_URL.format(yyyymmdd=trade_date.strftime("%Y%m%d"))


def parse_bhavcopy_archive(payload: bytes, *, symbol: str, series: str = "EQ") -> list[NSEEquityTurnover]:
    if not isinstance(payload, bytes) or not payload:
        raise ValueError("NSE bhavcopy archive is empty")
    if len(payload) > MAX_ARCHIVE_BYTES:
        raise ValueError("NSE bhavcopy archive exceeds the size limit")
    try:
        with ZipFile(BytesIO(payload)) as archive:
            files = [item for item in archive.infolist() if not item.is_dir()]
            if len(files) != 1:
                raise ValueError("NSE bhavcopy archive must contain exactly one file")
            member = files[0]
            if member.file_size > MAX_CSV_BYTES or member.file_size < 1:
                raise ValueError("NSE bhavcopy CSV has an invalid size")
            if not member.filename.lower().endswith(".csv"):
                raise ValueError("NSE bhavcopy archive member must be a CSV file")
            with archive.open(member) as stream:
                raw = stream.read(MAX_CSV_BYTES + 1)
            if len(raw) > MAX_CSV_BYTES:
                raise ValueError("NSE bhavcopy CSV exceeds the size limit")
    except BadZipFile as exc:
        raise ValueError("NSE bhavcopy response is not a valid ZIP archive") from exc
    try:
        csv_text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("NSE bhavcopy CSV is not valid UTF-8") from exc
    return parse_nse_cm_bhavcopy(csv_text, symbol=symbol, series=series)


class NSEBhavcopyDownloader:
    """Fetch a bounded date range; no orders, broker calls, or scanner integration."""

    def __init__(self, *, client: httpx.Client | None = None):
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(REQUEST_TIMEOUT_SECONDS),
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 VM-VMS market-data research",
                "Accept": "application/zip,text/csv,*/*",
                "Referer": "https://www.nseindia.com/",
            },
        )
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def fetch_day(self, trade_date: date, *, symbol: str, series: str = "EQ") -> list[NSEEquityTurnover]:
        with self._client.stream("GET", nse_bhavcopy_url(trade_date)) as response:
            if response.status_code == 404:
                return []
            if response.status_code in (403, 429):
                raise RuntimeError(
                    f"NSE bhavcopy request was blocked or rate-limited ({response.status_code})"
                )
            response.raise_for_status()
            chunks = bytearray()
            for chunk in response.iter_bytes():
                chunks.extend(chunk)
                if len(chunks) > MAX_ARCHIVE_BYTES:
                    raise ValueError("NSE bhavcopy archive exceeds the size limit")
        return parse_bhavcopy_archive(bytes(chunks), symbol=symbol, series=series)

    def fetch_range(
        self, from_date: date, to_date: date, *, symbol: str, series: str = "EQ"
    ) -> list[NSEEquityTurnover]:
        if to_date < from_date:
            raise ValueError("to_date must be on or after from_date")
        if (to_date - from_date).days + 1 > MAX_DATE_RANGE_DAYS:
            raise ValueError(f"NSE bhavcopy range cannot exceed {MAX_DATE_RANGE_DAYS} calendar days")
        results: list[NSEEquityTurnover] = []
        current = from_date
        while current <= to_date:
            results.extend(self.fetch_day(current, symbol=symbol, series=series))
            current = date.fromordinal(current.toordinal() + 1)
        dates = [item.trade_date for item in results]
        if len(set(dates)) != len(dates):
            raise ValueError("NSE bhavcopy range returned duplicate trading dates")
        return sorted(results, key=lambda item: item.trade_date)
