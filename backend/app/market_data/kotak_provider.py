"""Kotak Neo market-data adapter. No broker order methods are exposed."""
from __future__ import annotations
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse
import httpx
from backend.app.market_data.models import Candle, validate_candle_batch

class KotakNeoMarketData:
    """Market-data-only wrapper around an injected official NeoAPI client."""
    def __init__(self, client: Any):
        self._client = client

    @classmethod
    def from_consumer_key(cls, consumer_key: str) -> "KotakNeoMarketData":
        if not consumer_key or not consumer_key.strip():
            raise ValueError("Kotak Neo consumer key is required")
        try:
            from neo_api_client import NeoAPI
        except ImportError as exc:
            raise RuntimeError("Install the official SDK: pip install kotakneoapi>=3.0.1") from exc
        return cls(NeoAPI(consumer_key=consumer_key.strip(), environment="prod"))

    def fetch_historical_5m(self, *, exchange_segment: str, instrument_token: str,
                            from_date: date, to_date: date, symbol: str) -> list[Candle]:
        if exchange_segment not in {"nse_cm", "nse_fo", "bse_cm", "bse_fo"}:
            raise ValueError("Unsupported Kotak historical-data exchange segment")
        if not instrument_token or not instrument_token.strip():
            raise ValueError("Instrument token is required")
        if to_date < from_date or (to_date - from_date).days > 30:
            raise ValueError("Kotak 5-minute history request must cover at most 30 days")
        response = self._client.historical_data(
            neosymbol=f"{exchange_segment}|{instrument_token.strip()}",
            interval="5min", from_date=from_date.isoformat(), to_date=to_date.isoformat())
        if not isinstance(response, dict) or response.get("status") != "success":
            raise RuntimeError(f"Kotak historical-data request failed: {response!r}")
        rows = (response.get("data") or {}).get("candles")
        if not isinstance(rows, list):
            raise ValueError("Kotak historical response has no candles array")
        candles = []
        for index, row in enumerate(rows):
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                raise ValueError(f"Malformed Kotak candle row at index {index}")
            timestamp = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
            candles.append(Candle(symbol=symbol, timestamp=timestamp, open=float(row[1]),
                high=float(row[2]), low=float(row[3]), close=float(row[4]),
                volume=float(row[5]), timeframe="5m", complete=True))
        validate_candle_batch(candles)
        return candles

    def fetch_quotes(self, instruments: Iterable[dict[str, str]]) -> list[dict[str, Any]]:
        items = list(instruments)
        allowed = {"nse_cm", "nse_fo", "bse_cm", "bse_fo", "nse_com", "mcx_fo"}
        for item in items:
            if set(item) != {"instrument_token", "exchange_segment"}:
                raise ValueError("Each quote instrument needs token and exchange_segment")
            if item["exchange_segment"] not in allowed or not item["instrument_token"]:
                raise ValueError("Invalid Kotak quote instrument")
        results = []
        for offset in range(0, len(items), 50):
            response = self._client.quotes(instrument_tokens=items[offset:offset + 50],
                                           quote_type="all")
            if not isinstance(response, list):
                raise ValueError("Unexpected Kotak quotes response shape")
            results.extend(response)
        return results

    def scrip_master_urls(self) -> list[str]:
        response = self._client.scrip_master()
        urls = response.get("filesPaths") if isinstance(response, dict) else None
        if not isinstance(urls, list) or not urls:
            raise ValueError("Kotak scrip-master response contains no file paths")
        for url in urls:
            parsed = urlparse(str(url))
            if parsed.scheme != "https" or parsed.hostname != "lapi.kotaksecurities.com":
                raise ValueError("Kotak returned an unexpected scrip-master host")
        return [str(url) for url in urls]

    @staticmethod
    def download_scrip_master(url: str, destination: str | Path) -> Path:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "lapi.kotaksecurities.com":
            raise ValueError("Only official Kotak scrip-master URLs may be downloaded")
        response = httpx.get(url, timeout=30.0, follow_redirects=True)
        response.raise_for_status()
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(response.content)
        return path
