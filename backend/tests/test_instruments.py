from datetime import date

import pytest

from backend.app.market_data.instruments import (
    InstrumentKind, OptionRight, equity_universe, parse_instrument_rows,
    resolve_index_option,
)


def rows():
    return [
        {"tradingsymbol": "RELIANCE", "exchange": "NSE", "instrument_type": "EQ", "lot_size": "1"},
        {"tradingsymbol": "NIFTY27JAN27000CE", "exchange": "NFO", "instrument_type": "OPTIDX",
         "name": "NIFTY", "expiry": "2027-01-28", "strike": "27000", "option_type": "CE",
         "lot_size": "65", "tick_size": "0.05", "instrument_token": "1001"},
        {"tradingsymbol": "NIFTY27JAN27100CE", "exchange": "NFO", "instrument_type": "OPTIDX",
         "name": "NIFTY", "expiry": "2027-01-28", "strike": "27100", "option_type": "CE",
         "lot_size": "65"},
        {"tradingsymbol": "NIFTY27JAN27100PE", "exchange": "NFO", "instrument_type": "OPTIDX",
         "name": "NIFTY", "expiry": "2027-01-28", "strike": "27100", "option_type": "PE",
         "lot_size": "65"},
        {"tradingsymbol": "NIFTY27JAN27200CE", "exchange": "NFO", "instrument_type": "OPTIDX",
         "name": "NIFTY", "expiry": "2027-01-28", "strike": "27200", "option_type": "CE",
         "lot_size": "65", "active": "false"},
        {"tradingsymbol": "BANKNIFTY27JAN58000CE", "exchange": "NFO", "instrument_type": "OPTIDX",
         "name": "BANKNIFTY", "expiry": "2027-01-28", "strike": "58000", "option_type": "CE",
         "lot_size": "30"},
    ]


def test_parse_and_equity_universe_filters_segments():
    instruments = parse_instrument_rows(rows())
    equities = equity_universe(instruments)
    assert len(equities) == 1
    assert equities[0].symbol == "RELIANCE"
    assert equities[0].kind is InstrumentKind.EQUITY


def test_resolves_nearest_itm_call_and_put():
    instruments = parse_instrument_rows(rows())
    call = resolve_index_option(
        instruments, underlying="NIFTY", spot_price=27050,
        right=OptionRight.CE, as_of=date(2026, 12, 20),
    )
    put = resolve_index_option(
        instruments, underlying="NIFTY", spot_price=27050,
        right=OptionRight.PE, as_of=date(2026, 12, 20),
    )
    assert call.strike == 27000
    assert call.lot_size == 65
    assert put.strike == 27100


def test_resolver_excludes_expiry_day_by_default():
    instruments = parse_instrument_rows(rows())
    with pytest.raises(LookupError):
        resolve_index_option(
            instruments, underlying="NIFTY", spot_price=27050,
            right=OptionRight.CE, as_of=date(2027, 1, 28),
        )


def test_resolver_rejects_missing_underlying_contracts():
    instruments = parse_instrument_rows(rows())
    with pytest.raises(LookupError):
        resolve_index_option(
            instruments, underlying="SENSEX", spot_price=80000,
            right=OptionRight.CE, as_of=date(2026, 12, 20),
        )


def test_invalid_option_row_fails_closed():
    invalid = [{"tradingsymbol": "NIFTYCE", "exchange": "NFO",
                "instrument_type": "OPTIDX", "name": "NIFTY"}]
    with pytest.raises(ValueError, match="lacks"):
        parse_instrument_rows(invalid)


def test_parses_kotak_scrip_master_native_columns():
    kotak_rows = [
        {"pSymbol": "11536", "pGroup": "EQ", "pExchSeg": "nse_cm",
         "pSymbolName": "RELIANCE", "pTrdSymbol": "RELIANCE-EQ",
         "dTickSize ": "1", "lLotSize ": "1"},
        {"pSymbol": "98765", "pGroup": "", "pExchSeg": "nse_fo",
         "pInstType": "OPTIDX", "pSymbolName": "NIFTY",
         "pTrdSymbol": "NIFTY27JAN27000CE", "pOptionType": "CE",
         "dTickSize ": "5", "lLotSize ": "65", "lPrecision ": "2",
         "lExpiryDate ": "1801094400", "dStrikePrice;": "2700000"},
    ]
    parsed = parse_instrument_rows(kotak_rows)
    assert parsed[0].exchange == "NSE"
    assert parsed[0].token == "11536"
    assert parsed[1].exchange == "NFO"
    assert parsed[1].kind is InstrumentKind.INDEX_OPTION
    assert parsed[1].symbol == "NIFTY27JAN27000CE"
    assert parsed[1].underlying == "NIFTY"
    assert parsed[1].strike == 27000
    assert parsed[1].tick_size == 0.05
    assert parsed[1].lot_size == 65
    assert parsed[1].expiry is not None
