"""In-memory Kotak instrument catalogue built only from official scrip-master URLs."""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Iterable
from urllib.parse import urlparse

import httpx

from backend.app.market_data.instruments import Instrument, InstrumentKind, parse_instrument_rows


@dataclass(frozen=True, slots=True)
class CatalogItem:
    key: str
    instrument: Instrument


class KotakInstrumentCatalog:
    """Refreshes validated instrument records without writing broker files to disk."""

    def __init__(self, http_get=None):
        self._http_get = http_get or self._default_get
        self._items: dict[str, Instrument] = {}
        self._loaded_at: str | None = None

    @staticmethod
    def _default_get(url: str):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname != "lapi.kotaksecurities.com":
            raise ValueError("Only official Kotak scrip-master URLs may be fetched")
        response = httpx.get(url, timeout=30.0, follow_redirects=False)
        response.raise_for_status()
        return response.text

    def refresh(self, urls: Iterable[str]) -> int:
        parsed_items: dict[str, Instrument] = {}
        for url in urls:
            text = self._http_get(url)
            if not isinstance(text, str) or not text.strip():
                raise ValueError("Kotak scrip-master file is empty or not text CSV")
            reader = csv.DictReader(io.StringIO(text))
            if not reader.fieldnames:
                raise ValueError("Kotak scrip-master CSV has no header")
            rows = list(reader)
            if not rows:
                continue
            for item in parse_instrument_rows(rows):
                if not item.active or not item.token:
                    continue
                key = f"{item.exchange}:{item.token}"
                previous = parsed_items.get(key)
                if previous is not None and previous != item:
                    raise ValueError("Conflicting duplicate instrument token in Kotak master")
                parsed_items[key] = item
        if not parsed_items:
            raise ValueError("Kotak scrip-master files contained no supported active NSE instruments")
        from datetime import datetime, timezone
        self._items = parsed_items
        self._loaded_at = datetime.now(timezone.utc).isoformat()
        return len(self._items)

    def search(self, *, query: str = "", kind: str = "ALL", limit: int = 100) -> list[CatalogItem]:
        if not 1 <= limit <= 500:
            raise ValueError("Catalogue result limit must be between 1 and 500")
        normalized = query.strip().upper()
        if kind not in {"ALL", "EQUITY", "INDEX_OPTION", "STOCK_OPTION"}:
            raise ValueError("Unsupported instrument catalogue filter")
        found = []
        for key, item in self._items.items():
            if kind != "ALL" and item.kind.value != kind:
                continue
            haystack = " ".join((item.symbol, item.underlying or "", item.exchange)).upper()
            if normalized and normalized not in haystack:
                continue
            found.append(CatalogItem(key, item))
        return sorted(found, key=lambda x: (x.instrument.kind.value, x.instrument.symbol))[:limit]

    def fno_stock_universe(self) -> list[dict[str, int | str | None]]:
        """Return active F&O underlyings and an unambiguous matching NSE cash key."""
        counts: dict[str, int] = {}
        for item in self._items.values():
            if (
                item.active
                and item.exchange == "NFO"
                and item.kind is InstrumentKind.STOCK_OPTION
                and item.underlying
                and item.expiry is not None
            ):
                counts[item.underlying] = counts.get(item.underlying, 0) + 1

        cash_by_underlying: dict[str, list[str]] = {}
        for item in self._items.values():
            if item.active and item.exchange == "NSE" and item.kind is InstrumentKind.EQUITY:
                base_symbol = item.symbol.split("-", 1)[0]
                cash_by_underlying.setdefault(base_symbol, []).append(
                    f"{item.exchange}:{item.token}" if item.token else ""
                )

        result = []
        for symbol in sorted(counts):
            cash_keys = [key for key in cash_by_underlying.get(symbol, []) if key]
            result.append({
                "symbol": symbol,
                "active_option_contracts": counts[symbol],
                "cash_instrument_key": cash_keys[0] if len(cash_keys) == 1 else None,
            })
        return result

    def fno_cash_instruments(self) -> list[CatalogItem]:
        """Return only uniquely mapped NSE cash records for active F&O underlyings."""
        keys = {
            row["cash_instrument_key"]
            for row in self.fno_stock_universe()
            if row.get("cash_instrument_key")
        }
        return [
            CatalogItem(key=key, instrument=self._items[key])
            for key in sorted(keys)
            if key in self._items
        ]

    def resolve_keys(self, keys: list[str]) -> list[Instrument]:
        """Resolve UI selections by unique exchange:token catalogue keys."""
        if not keys or len(keys) > 3000:
            raise ValueError("Select between 1 and 3000 catalogue instruments")
        if len(set(keys)) != len(keys):
            raise ValueError("Duplicate instrument selection")
        result = []
        for key in keys:
            instrument = self._items.get(key)
            if instrument is None:
                raise ValueError("One or more selected instruments are not in the current validated catalogue")
            result.append(instrument)
        return result

    def resolve_symbols(self, symbols: list[str]) -> list[Instrument]:
        """Compatibility helper; rejects ambiguous trading symbols."""
        if not symbols or len(symbols) > 3000:
            raise ValueError("Select between 1 and 3000 catalogue instruments")
        if len(set(symbols)) != len(symbols):
            raise ValueError("Duplicate instrument selection")
        matches = [item for item in self._items.values() if item.symbol in set(symbols)]
        by_symbol: dict[str, list[Instrument]] = {}
        for item in matches:
            by_symbol.setdefault(item.symbol, []).append(item)
        if any(len(by_symbol.get(symbol, [])) != 1 for symbol in symbols):
            raise ValueError("Trading symbol selection is ambiguous; use unique catalogue keys")
        if len(matches) != len(symbols):
            raise ValueError("One or more selected symbols are not in the current validated catalogue")
        return [by_symbol[symbol][0] for symbol in symbols]

    @property
    def loaded_at(self) -> str | None:
        return self._loaded_at

    @property
    def count(self) -> int:
        return len(self._items)
