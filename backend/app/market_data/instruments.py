"""Validated NSE instrument-master parsing and option contract resolution.

Input is an explicitly supplied CSV export. This module does not download data
or connect to a broker. Column names are normalized and mapped by documented
aliases; unsupported vendor formats fail closed.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Iterable


class InstrumentKind(StrEnum):
    EQUITY = "EQUITY"
    INDEX_OPTION = "INDEX_OPTION"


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
    "symbol": ("tradingsymbol", "trading_symbol", "symbol"),
    "exchange": ("exchange", "exch"),
    "kind": ("instrument_type", "instrumenttype", "kind", "segment"),
    "underlying": ("name", "underlying", "underlying_symbol"),
    "expiry": ("expiry", "expiry_date"),
    "strike": ("strike", "strike_price"),
    "right": ("option_type", "optiontype", "right"),
    "lot_size": ("lot_size", "lotsize"),
    "tick_size": ("tick_size", "ticksize"),
    "token": ("instrument_token", "token", "security_id"),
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
        if kind_text in {"EQ", "EQUITY", "NSE"} and exchange == "NSE":
            kind = InstrumentKind.EQUITY
        elif kind_text in {"OPTIDX", "INDEX_OPTION", "OPTION"} and exchange in {"NFO", "NSEFO"}:
            kind = InstrumentKind.INDEX_OPTION
        else:
            # Other derivatives/segments are intentionally ignored.
            continue
        key = (exchange, symbol)
        if key in seen:
            raise ValueError(f"Duplicate instrument: {exchange}:{symbol}")
        seen.add(key)
        try:
            lot_size = int(row.get("lot_size", "1"))
            tick_size = float(row.get("tick_size", "0.05"))
            strike = float(row["strike"]) if row.get("strike") else None
        except ValueError as exc:
            raise ValueError(f"Invalid numeric instrument field for {symbol}") from exc
        if lot_size <= 0 or tick_size <= 0 or (strike is not None and strike < 0):
            raise ValueError(f"Invalid lot size, tick size or strike for {symbol}")
        expiry = _parse_date(row["expiry"]) if row.get("expiry") else None
        right_text = row.get("right", "").upper()
        right = OptionRight(right_text) if right_text in {"CE", "PE"} else None
        underlying = row.get("underlying", "").upper() or None
        if kind is InstrumentKind.INDEX_OPTION and (
            expiry is None or strike is None or right is None or not underlying
        ):
            raise ValueError(f"Index option {symbol} lacks expiry/strike/right/underlying")
        active = row.get("active", "true").lower() not in {"0", "false", "no", "inactive"}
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
    if spot_price <= 0:
        raise ValueError("Spot price must be positive")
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
