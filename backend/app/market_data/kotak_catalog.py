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
        if kind not in {"ALL", "EQUITY", "INDEX_OPTION"}:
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

    def resolve_symbols(self, symbols: list[str]) -> list[Instrument]:
        if not symbols or len(symbols) > 50:
            raise ValueError("Select between 1 and 50 catalogue instruments")
        wanted = set(symbols)
        if len(wanted) != len(symbols):
            raise ValueError("Duplicate instrument selection")
        result = [item for item in self._items.values() if item.symbol in wanted]
        if len(result) != len(wanted):
            raise ValueError("One or more selected symbols are not in the current validated catalogue")
        return result

    @property
    def loaded_at(self) -> str | None:
        return self._loaded_at

    @property
    def count(self) -> int:
        return len(self._items)
