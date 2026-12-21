"""Kotak Neo market-data adapter. No broker order methods are exposed."""
from __future__ import annotations
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse
import httpx
from backend.app.market_data.models import (Candle, DailyCandle, validate_candle_batch, validate_daily_candle_batch)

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
                            from_date: date, to_date: date, symbol: str,
                            as_of: datetime | None = None) -> list[Candle]:
        """Fetch completed 5-minute OHLCV bars; discard the still-forming interval."""
        reference = as_of or datetime.now(timezone.utc)
        if not isinstance(reference, datetime) or reference.tzinfo is None or reference.utcoffset() is None:
            raise ValueError("as_of must be a timezone-aware datetime")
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
            if timestamp.tzinfo is None or timestamp.utcoffset() is None:
                raise ValueError(f"Kotak candle timestamp at index {index} must be timezone-aware")
            # Kotak timestamps identify the candle's start. Do not expose a
            # candle to indicators until its full five-minute interval elapsed.
            if timestamp + timedelta(minutes=5) > reference:
                continue
            candles.append(Candle(symbol=symbol, timestamp=timestamp, open=float(row[1]),
                high=float(row[2]), low=float(row[3]), close=float(row[4]),
                volume=float(row[5]), timeframe="5m", complete=True))
        if candles:
            validate_candle_batch(candles)
        return candles

    def fetch_historical_daily(self, *, exchange_segment: str, instrument_token: str,
                               from_date: date, to_date: date, symbol: str) -> list[DailyCandle]:
        """Fetch daily OHLCV only; Kotak's documented candle rows do not supply traded value."""
        if exchange_segment not in {"nse_cm", "nse_fo", "bse_cm", "bse_fo"}:
            raise ValueError("Unsupported Kotak daily-data exchange segment")
        if not instrument_token or not instrument_token.strip():
            raise ValueError("Instrument token is required")
        if to_date < from_date or (to_date - from_date).days > 180:
            raise ValueError("Kotak daily history request must cover at most 180 days")
        response = self._client.historical_data(
            neosymbol=f"{exchange_segment}|{instrument_token.strip()}",
            interval="D", from_date=from_date.isoformat(), to_date=to_date.isoformat())
        if not isinstance(response, dict) or response.get("status") != "success":
            raise RuntimeError("Kotak daily historical-data request failed")
        rows = (response.get("data") or {}).get("candles")
        if not isinstance(rows, list):
            raise ValueError("Kotak daily response has no candles array")
        candles = []
        for index, row in enumerate(rows):
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                raise ValueError(f"Malformed Kotak daily candle row at index {index}")
            try:
                timestamp = datetime.fromisoformat(str(row[0]).replace("Z", "+00:00"))
                values = [float(row[position]) for position in range(1, 6)]
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Malformed Kotak daily candle values at index {index}") from exc
            candles.append(DailyCandle(symbol=symbol, timestamp=timestamp,
                open=values[0], high=values[1], low=values[2],
                close=values[3], volume=values[4]))
        validate_daily_candle_batch(candles)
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

    @staticmethod
    def normalize_quote(row: dict[str, Any]) -> dict[str, Any]:
        """Normalize documented Kotak quote fields without inventing unavailable metrics."""
        from datetime import timezone
        from math import isfinite

        if not isinstance(row, dict):
            raise ValueError("Kotak quote row must be an object")

        def number(name: str, *, required: bool = False) -> float | None:
            raw = row.get(name)
            if raw in (None, ""):
                if required:
                    raise ValueError(f"Kotak quote is missing {name}")
                return None
            try:
                value = float(raw)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Kotak quote {name} is malformed") from exc
            if not isfinite(value):
                raise ValueError(f"Kotak quote {name} must be finite")
            return value

        token = str(row.get("exchange_token") or "").strip()
        segment = str(row.get("exchange") or "").strip()
        if not token or not segment:
            raise ValueError("Kotak quote instrument identity is missing")
        ltp = number("ltp", required=True)
        if ltp is None or ltp <= 0:
            raise ValueError("Kotak quote LTP must be positive")

        stamp_raw = row.get("lstup_time")
        observed_at = None
        if stamp_raw not in (None, "", "0", 0):
            try:
                observed_at = datetime.fromtimestamp(float(stamp_raw), tz=timezone.utc)
            except (TypeError, ValueError, OverflowError, OSError) as exc:
                raise ValueError("Kotak quote timestamp is invalid") from exc

        depth = row.get("depth") if isinstance(row.get("depth"), dict) else {}
        buys = depth.get("buy") if isinstance(depth.get("buy"), list) else []
        sells = depth.get("sell") if isinstance(depth.get("sell"), list) else []

        def best_price(levels: list[Any]) -> float | None:
            if not levels:
                return None
            first = levels[0]
            if not isinstance(first, dict):
                raise ValueError("Kotak quote depth level is malformed")
            raw = first.get("price")
            if raw in (None, "", "0", 0):
                return None
            try:
                value = float(raw)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("Kotak quote depth price is malformed") from exc
            if not isfinite(value) or value <= 0:
                raise ValueError("Kotak quote depth price must be positive")
            return value

        bid, ask = best_price(buys), best_price(sells)
        if bid is not None and ask is not None and ask < bid:
            raise ValueError("Kotak quote best ask is below best bid")
        volume = number("last_volume")
        avg_price = number("avg_cost")
        traded_value = (
            volume * avg_price
            if volume is not None and avg_price is not None and volume >= 0 and avg_price >= 0
            else None
        )
        return {
            "instrument_token": token,
            "exchange_segment": segment,
            "display_symbol": str(row.get("display_symbol") or ""),
            "observed_at": observed_at.isoformat() if observed_at else None,
            "ltp": ltp,
            "daily_move_pct": number("per_change"),
            "bid": bid,
            "ask": ask,
            "cumulative_volume": volume,
            "vwap": avg_price,
            "session_traded_value": traded_value,
            "rvol": None,
            "average_turnover": None,
            "quality_ready": False,
            "missing_quality_fields": [
                name for name, value in (
                    ("observed_at", observed_at),
                    ("daily_move_pct", number("per_change")),
                    ("bid", bid),
                    ("ask", ask),
                    ("rvol", None),
                    ("average_turnover", None),
                ) if value is None
            ],
        }

    def fetch_normalized_quotes(self, instruments: Iterable[dict[str, str]]) -> list[dict[str, Any]]:
        """Fetch real quotes and normalize only fields present in Kotak's response."""
        return [self.normalize_quote(row) for row in self.fetch_quotes(instruments)]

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

    MAX_SCRIP_MASTER_BYTES = 50 * 1024 * 1024

    @staticmethod
    def download_scrip_master(url: str, destination: str | Path) -> Path:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "lapi.kotaksecurities.com":
            raise ValueError("Only official Kotak scrip-master URLs may be downloaded")
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".part")
        total = 0
        try:
            with httpx.stream("GET", url, timeout=30.0, follow_redirects=False) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    raise ValueError("Kotak scrip-master redirects are not followed")
                response.raise_for_status()
                final_url = urlparse(str(response.url))
                if final_url.scheme != "https" or final_url.hostname != "lapi.kotaksecurities.com":
                    raise ValueError("Kotak scrip-master redirect left the official host")
                length = response.headers.get("content-length")
                if length is not None:
                    try:
                        if int(length) < 0 or int(length) > KotakNeoMarketData.MAX_SCRIP_MASTER_BYTES:
                            raise ValueError("Kotak scrip-master download exceeds size limit")
                    except ValueError as exc:
                        if str(exc) == "Kotak scrip-master download exceeds size limit":
                            raise
                        raise ValueError("Kotak scrip-master content length is invalid") from exc
                with temporary.open("wb") as output:
                    for chunk in response.iter_bytes(chunk_size=64 * 1024):
                        total += len(chunk)
                        if total > KotakNeoMarketData.MAX_SCRIP_MASTER_BYTES:
                            raise ValueError("Kotak scrip-master download exceeds size limit")
                        output.write(chunk)
            temporary.replace(path)
            return path
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
