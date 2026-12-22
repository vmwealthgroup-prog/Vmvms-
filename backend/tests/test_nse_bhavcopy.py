from datetime import date

import pytest

from backend.app.market_data.nse_bhavcopy import (
    average_actual_turnover,
    parse_nse_cm_bhavcopy,
    parse_nse_cm_bhavcopy_universe,
)


HEADER = "TradDt,TckrSymb,SctySrs,TtlTradgVol,TtlTrfVal,FinInstrmTp\n"
DATA = (
    HEADER
    + "2026-12-18,ABC,EQ,1000,125000.50,STK\n"
    + "2026-12-17,ABC,EQ,500,60000,STK\n"
    + "2026-12-18,ABC,BE,9000,999999,STK\n"
    + "2026-12-18,XYZ,EQ,8000,888888,STK\n"
)


def test_nse_udiff_parser_uses_exchange_reported_traded_value_and_eq_series():
    rows = parse_nse_cm_bhavcopy(DATA, symbol="abc", series="EQ")
    assert [row.trade_date for row in rows] == [date(2026, 12, 17), date(2026, 12, 18)]
    assert [row.traded_quantity for row in rows] == [500, 1000]
    assert [row.traded_value for row in rows] == [60000.0, 125000.50]
    assert average_actual_turnover(rows, minimum_sessions=2) == 92500.25


def test_nse_udiff_parser_does_not_substitute_price_times_volume():
    rows = parse_nse_cm_bhavcopy(HEADER + "2026-12-18,ABC,EQ,1000,123456,STK\n", symbol="ABC")
    assert rows[0].traded_value == 123456.0
    assert rows[0].traded_value != rows[0].traded_quantity * 100


def test_nse_udiff_parser_requires_actual_turnover_columns():
    with pytest.raises(ValueError, match="missing required"):
        parse_nse_cm_bhavcopy("TradDt,TckrSymb,SctySrs,TtlTradgVol\n", symbol="ABC")


def test_nse_udiff_parser_rejects_invalid_and_duplicate_rows():
    with pytest.raises(ValueError, match="positive"):
        parse_nse_cm_bhavcopy(HEADER + "2026-12-18,ABC,EQ,1000,0,STK\n", symbol="ABC")
    duplicate = HEADER + "2026-12-18,ABC,EQ,1000,123,STK\n" * 2
    with pytest.raises(ValueError, match="Duplicate"):
        parse_nse_cm_bhavcopy(duplicate, symbol="ABC")


def test_average_actual_turnover_fails_closed_when_history_is_short():
    rows = parse_nse_cm_bhavcopy(DATA, symbol="ABC")
    assert average_actual_turnover(rows, minimum_sessions=3) is None
    with pytest.raises(ValueError, match="positive integer"):
        average_actual_turnover(rows, minimum_sessions=0)


def test_universe_parser_groups_all_eq_symbols_from_one_archive():
    grouped = parse_nse_cm_bhavcopy_universe(DATA, series="EQ")
    assert set(grouped) == {"ABC", "XYZ"}
    assert len(grouped["ABC"]) == 2
    assert grouped["XYZ"][0].traded_value == 888888


def test_universe_parser_rejects_duplicate_symbol_date_rows():
    duplicate = HEADER + "2026-12-18,ABC,EQ,1000,123,STK\n" * 2
    with pytest.raises(ValueError, match="Duplicate"):
        parse_nse_cm_bhavcopy_universe(duplicate)
