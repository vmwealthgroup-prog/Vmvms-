"""Validated NSE instrument-master parsing and option contract resolution.

Input is an explicitly supplied CSV export. This module does not download data
or connect to a broker. Column names are normalized and mapped by documented
aliases; unsupported vendor formats fail closed.
"""
from __future__ import annotations

import csv
from math import isfinite
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo


class InstrumentKind(StrEnum):
    EQUITY = "EQUITY"
    INDEX_OPTION = "INDEX_OPTION"
    STOCK_OPTION = "STOCK_OPTION"


class OptionRight(StrEnum):
    CE = "CE"
    PE = "PE"


@dataclass(frozen=True, slots=True)
class Instrument:
    symbol: str
    exchange: str
    kind: InstrumentKind
    underlying: str | None = None
    expiry: date | None = None
    strike: float | None = None
    option_right: OptionRight | None = None
    lot_size: int = 1
    tick_size: float = 0.05
    token: str | None = None
    active: bool = True


@dataclass(frozen=True, slots=True)
class OptionContract:
    symbol: str
    underlying: str
    expiry: date
    strike: float
    right: OptionRight
    lot_size: int
    tick_size: float
    token: str | None


ALIASES = {
    "symbol": ("tradingsymbol", "trading_symbol", "ptrdsymbol", "psymbolname", "symbol"),
    "exchange": ("exchange", "exch", "pexchseg"),
    "kind": ("instrument_type", "instrumenttype", "pinsttype", "pgroup", "kind", "segment"),
    "underlying": ("name", "underlying", "underlying_symbol", "psymbolname"),
    "expiry": ("expiry", "expiry_date", "lexpirydate"),
    "strike": ("strike", "strike_price", "dstrikeprice;"),
    "right": ("option_type", "optiontype", "poptiontype", "right"),
    "lot_size": ("lot_size", "lotsize", "llotsize"),
    "tick_size": ("tick_size", "ticksize", "dticksize"),
    "precision": ("precision", "lprecision"),
    "token": ("instrument_token", "token", "security_id", "psymbol"),
    "active": ("active", "is_active"),
}


def _normalize(row: dict[str, str]) -> dict[str, str]:
    lowered = {str(k).strip().lower(): (v or "").strip() for k, v in row.items() if k}
    result: dict[str, str] = {}
    for target, aliases in ALIASES.items():
        for alias in aliases:
            if alias in lowered and lowered[alias] != "":
                result[target] = lowered[alias]
                break
    return result


def _parse_date(value: str) -> date:
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            pass
    raise ValueError(f"Unsupported instrument expiry date: {value!r}")


def _parse_expiry(value: str) -> date:
    """Parse a calendar date or Kotak's integer epoch with its documented offset."""
    if value.lstrip("-").isdigit():
        epoch = int(value)
        if epoch <= 0:
            raise ValueError("Instrument expiry epoch must be positive")
        try:
            return datetime.fromtimestamp(
                epoch + 315511200, tz=ZoneInfo("Asia/Kolkata")
            ).date()
        except (OverflowError, OSError, ValueError) as exc:
            raise ValueError(f"Instrument expiry epoch is out of range: {value!r}") from exc
    return _parse_date(value)


def parse_instrument_rows(rows: Iterable[dict[str, str]]) -> list[Instrument]:
    instruments: list[Instrument] = []
    seen: set[tuple[str, str]] = set()
    for raw in rows:
        row = _normalize(raw)
        if not row:
            continue
        required = ("symbol", "exchange", "kind")
        missing = [key for key in required if key not in row]
        if missing:
            raise ValueError(f"Instrument row missing required fields: {', '.join(missing)}")
        symbol = row["symbol"].upper()
        exchange = row["exchange"].upper()
        kind_text = row["kind"].upper()
        if kind_text in {"EQ", "EQUITY", "NSE"} and exchange in {"NSE", "NSE_CM"}:
            kind = InstrumentKind.EQUITY
            exchange = "NSE"
        elif kind_text in {"OPTIDX", "INDEX_OPTION", "OPTION"} and exchange in {"NFO", "NSEFO", "NSE_FO"}:
            kind = InstrumentKind.INDEX_OPTION
            exchange = "NFO"
        elif kind_text in {"OPTSTK", "STOCK_OPTION"} and exchange in {"NFO", "NSEFO", "NSE_FO"}:
            kind = InstrumentKind.STOCK_OPTION
            exchange = "NFO"
        else:
            # Other derivatives/segments are intentionally ignored.
            continue
        key = (exchange, symbol)
        if key in seen:
            raise ValueError(f"Duplicate instrument: {exchange}:{symbol}")
        seen.add(key)
        try:
            lot_raw = float(row.get("lot_size", "1"))
            precision_raw = float(row.get("precision", "2")) if row.get("precision") else 2.0
            raw_values = {str(k).strip().lower(): (v or "").strip() for k, v in raw.items() if k}
            # Kotak dticksize is an integer scaled by precision; prefer its own
            # raw value even when a normalized tick_size alias is also present.
            tick_raw = float(raw_values["dticksize"] if raw_values.get("dticksize") else row.get("tick_size", "0.05"))
            strike_raw = float(raw_values["dstrikeprice;"] if raw_values.get("dstrikeprice;") else row["strike"]) if row.get("strike") else None
            if (not all(isfinite(value) for value in
                        (lot_raw, precision_raw, tick_raw))
                    or (strike_raw is not None and not isfinite(strike_raw))):
                raise ValueError("Non-finite numeric field")
            if not lot_raw.is_integer():
                raise ValueError("Lot size must be a whole number")
            if not precision_raw.is_integer() or not 0 <= precision_raw <= 8:
                raise ValueError("Precision must be an integer from 0 to 8")
            lot_size = int(lot_raw)
            precision = int(precision_raw)
            scale = 10 ** precision
            raw_keys = set(raw_values)
            tick_size = tick_raw / scale if "dticksize" in raw_keys else tick_raw
            strike = (strike_raw / scale if strike_raw is not None and "dstrikeprice;" in raw_keys
                      else strike_raw)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"Invalid numeric instrument field for {symbol}") from exc
        if lot_size <= 0 or tick_size <= 0:
            raise ValueError(f"Invalid lot size, tick size or strike for {symbol}")
        if kind in {InstrumentKind.INDEX_OPTION, InstrumentKind.STOCK_OPTION} and (strike is None or strike <= 0):
            raise ValueError(f"Option {symbol} must have a positive strike")
        expiry = None
        if row.get("expiry"):
            expiry = _parse_expiry(row["expiry"])
        right_text = row.get("right", "").upper()
        right = OptionRight(right_text) if right_text in {"CE", "PE"} else None
        underlying = row.get("underlying", "").upper() or None
        if kind in {InstrumentKind.INDEX_OPTION, InstrumentKind.STOCK_OPTION} and (
            expiry is None or strike is None or right is None or not underlying
        ):
            raise ValueError(f"Option {symbol} lacks expiry/strike/right/underlying")
        raw_active = next(
            (str(value or "").strip().lower()
             for key, value in raw.items()
             if str(key).strip().lower() in {"active", "is_active"}),
            "true",
        )
        active_text = raw_active
        if active_text not in {"1", "true", "yes", "active", "0", "false", "no", "inactive"}:
            raise ValueError(f"Invalid active flag for {symbol}: {active_text!r}")
        active = active_text in {"1", "true", "yes", "active"}
        instruments.append(Instrument(
            symbol=symbol, exchange=exchange, kind=kind, underlying=underlying,
            expiry=expiry, strike=strike, option_right=right,
            lot_size=lot_size, tick_size=tick_size,
            token=row.get("token") or None, active=active,
        ))
    return instruments


def load_instrument_csv(path: str | Path) -> list[Instrument]:
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        return parse_instrument_rows(csv.DictReader(handle))


def equity_universe(instruments: Iterable[Instrument]) -> list[Instrument]:
    return sorted(
        (item for item in instruments if item.kind is InstrumentKind.EQUITY and item.active),
        key=lambda item: item.symbol,
    )


def resolve_index_option(
    instruments: Iterable[Instrument],
    *,
    underlying: str,
    spot_price: float,
    right: OptionRight,
    as_of: date,
    exclude_expiry_day: bool = True,
) -> OptionContract:
    """Select nearest non-expired expiry and nearest one-strike-ITM contract."""
    if (
        not isinstance(spot_price, (int, float))
        or isinstance(spot_price, bool)
        or not isfinite(spot_price)
        or spot_price <= 0
    ):
        raise ValueError("Spot price must be a finite positive number")
    candidates = [
        item for item in instruments
        if item.active
        and item.kind is InstrumentKind.INDEX_OPTION
        and item.exchange in {"NFO", "NSEFO"}
        and item.underlying == underlying.upper()
        and item.option_right is right
        and item.expiry is not None
        and item.expiry >= as_of
        and not (exclude_expiry_day and item.expiry == as_of)
    ]
    for item in candidates:
        if (
            not isinstance(item.symbol, str)
            or not item.symbol.strip()
            or not isinstance(item.underlying, str)
            or not item.underlying.strip()
            or not isinstance(item.strike, (int, float))
            or isinstance(item.strike, bool)
            or not isfinite(item.strike)
            or item.strike <= 0
            or not isinstance(item.lot_size, int)
            or isinstance(item.lot_size, bool)
            or item.lot_size <= 0
            or not isinstance(item.tick_size, (int, float))
            or isinstance(item.tick_size, bool)
            or not isfinite(item.tick_size)
            or item.tick_size <= 0
        ):
            raise ValueError(f"Invalid option contract in instrument universe: {item.symbol!r}")
    if not candidates:
        raise LookupError(f"No eligible {underlying} {right.value} contracts in instrument master")
    nearest_expiry = min(item.expiry for item in candidates if item.expiry is not None)
    expiry_rows = [item for item in candidates if item.expiry == nearest_expiry]
    if right is OptionRight.CE:
        itm = [item for item in expiry_rows if item.strike is not None and item.strike <= spot_price]
        chosen = max(itm, key=lambda item: item.strike) if itm else min(
            expiry_rows, key=lambda item: abs(item.strike - spot_price)
        )
    else:
        itm = [item for item in expiry_rows if item.strike is not None and item.strike >= spot_price]
        chosen = min(itm, key=lambda item: item.strike) if itm else min(
            expiry_rows, key=lambda item: abs(item.strike - spot_price)
        )
    assert chosen.expiry is not None and chosen.strike is not None and chosen.option_right is not None
    return OptionContract(
        symbol=chosen.symbol, underlying=chosen.underlying or underlying.upper(),
        expiry=chosen.expiry, strike=chosen.strike, right=chosen.option_right,
        lot_size=chosen.lot_size, tick_size=chosen.tick_size, token=chosen.token,
    )
