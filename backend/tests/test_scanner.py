from datetime import date, datetime, timedelta, timezone

import pytest

from backend.app.market_data.instruments import OptionRight, parse_instrument_rows
from backend.app.market_data.models import Candle
from backend.app.strategy.scanner import ScannerConfig, scan_cash_candidate, scan_cash_universe, scan_index_option_candidate


def history(symbol="RELIANCE", count=205):
    start = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
    result = []
    for i in range(count):
        close = 100 + i * 0.15
        result.append(Candle(symbol, start + timedelta(minutes=5*i),
                             close - .05, close + .15, close - .15,
                             close, 1000))
    return result


def flat_history(symbol="NIFTY", count=205):
    start = datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc)
    return [
        Candle(symbol, start + timedelta(minutes=5*i), 27000, 27010, 26990, 27000, 1000)
        for i in range(count)
    ]


def option_master():
    rows = [{
        "tradingsymbol": "NIFTY27JAN27000CE", "exchange": "NFO",
        "instrument_type": "OPTIDX", "name": "NIFTY",
        "expiry": "2027-01-28", "strike": "27000", "option_type": "CE",
        "lot_size": "65", "tick_size": "0.05", "instrument_token": "123",
    }]
    return parse_instrument_rows(rows)


def test_cash_scanner_rejects_insufficient_price_history():
    with pytest.raises(ValueError, match="201"):
        scan_cash_candidate("RELIANCE", history(count=200), daily_move_pct=4,
                            rvol=3, spread_pct=.1, average_turnover=10_000_000)


def test_cash_scanner_reports_missing_trend_and_setup_without_ordering():
    result = scan_cash_candidate("RELIANCE", history(), daily_move_pct=4,
                                 rvol=3, spread_pct=.1, average_turnover=10_000_000)
    assert result.category == "CASH"
    assert result.eligible is False
    assert result.rejections
    assert result.contract is None


def test_cash_universe_missing_quality_data_fails_closed():
    results = scan_cash_universe({"RELIANCE": history()}, {})
    assert len(results) == 1
    assert results[0].eligible is False
    assert "Input/data validation failed" in results[0].rejections[0]


def test_scanner_config_rejects_minimum_score_above_100():
    config = ScannerConfig(minimum_score=101)
    with pytest.raises(ValueError, match="minimum_score"):
        scan_cash_candidate("RELIANCE", history(), daily_move_pct=4,
                            rvol=3, spread_pct=.1, average_turnover=10_000_000,
                            config=config)


def test_option_scanner_requires_aligned_underlying_and_valid_contract():
    with pytest.raises(ValueError, match="no aligned"):
        scan_index_option_candidate(
            option_master(), underlying="NIFTY", underlying_candles=flat_history(),
            spot_price=27000, as_of=date(2026, 12, 21), option_rvol=3,
            option_spread_pct=.1, option_average_turnover=10_000_000,
        )


def test_option_scanner_rejects_conflicting_option_right():
    with pytest.raises(ValueError, match="conflicts"):
        scan_index_option_candidate(
            option_master(), underlying="NIFTY", underlying_candles=history(),
            spot_price=27000, as_of=date(2026, 12, 21), option_rvol=3,
            option_spread_pct=.1, option_average_turnover=10_000_000,
            right=OptionRight.PE,
        )



@pytest.mark.parametrize("config", [
    ScannerConfig(min_price=float("nan")),
    ScannerConfig(max_price=float("inf")),
    ScannerConfig(min_price=0),
    ScannerConfig(min_price=200, max_price=100),
    ScannerConfig(preferred_rvol=1, min_rvol=2),
    ScannerConfig(preferred_spread_pct=.6, max_spread_pct=.5),
    ScannerConfig(minimum_score=101),
    ScannerConfig(minimum_score=True),
])
def test_cash_scanner_rejects_invalid_configuration(config):
    with pytest.raises(ValueError):
        scan_cash_candidate("RELIANCE", history(), daily_move_pct=4,
                            rvol=3, spread_pct=.1, average_turnover=10_000_000,
                            config=config)


@pytest.mark.parametrize("value", [True, float("nan"), float("inf"), "3"])
def test_cash_scanner_rejects_invalid_quality_values(value):
    with pytest.raises(ValueError):
        scan_cash_candidate("RELIANCE", history(), daily_move_pct=4,
                            rvol=value, spread_pct=.1, average_turnover=10_000_000)



@pytest.mark.parametrize("history_value,quality_value", [
    (None, {}),
    ((), {"daily_move_pct": 4, "rvol": 3, "spread_pct": .1, "average_turnover": 10_000_000}),
    (history(), None),
    (history(), {"daily_move_pct": 4, "rvol": "3", "spread_pct": .1, "average_turnover": 10_000_000}),
])
def test_cash_universe_malformed_inputs_fail_closed(history_value, quality_value):
    results = scan_cash_universe({"RELIANCE": history_value},
                                 {"RELIANCE": quality_value} if quality_value is not None else {"RELIANCE": None})
    assert len(results) == 1
    assert results[0].eligible is False
    assert results[0].score == 0
    assert "Input/data validation failed" in results[0].rejections[0]


def test_cash_scanner_requires_ema200_trend_alignment(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.scanner as scanner

    monkeypatch.setattr(scanner, "calculate_snapshot", lambda _: SimpleNamespace(
        close=130.0, vwap=120.0, ema9=129.0, ema20=125.0,
        ema200=140.0, atr14=2.0,
    ))
    direction, _, _, _ = scanner._direction_and_structure(
        history(), 3.0, ScannerConfig()
    )
    assert direction is None


def test_cash_scanner_allows_long_only_above_ema200(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.scanner as scanner

    monkeypatch.setattr(scanner, "calculate_snapshot", lambda _: SimpleNamespace(
        close=130.0, vwap=120.0, ema9=129.0, ema20=125.0,
        ema200=128.0, atr14=2.0,
    ))
    direction, _, _, _ = scanner._direction_and_structure(
        history(), 3.0, ScannerConfig()
    )
    assert direction == "LONG"


def test_cash_scanner_rejects_short_above_ema200(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.scanner as scanner

    monkeypatch.setattr(scanner, "calculate_snapshot", lambda _: SimpleNamespace(
        close=100.0, vwap=110.0, ema9=101.0, ema20=105.0,
        ema200=95.0, atr14=2.0,
    ))
    direction, _, _, _ = scanner._direction_and_structure(
        history(), 3.0, ScannerConfig()
    )
    assert direction is None


def test_cash_scanner_allows_short_only_below_ema200(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.scanner as scanner

    monkeypatch.setattr(scanner, "calculate_snapshot", lambda _: SimpleNamespace(
        close=69.0, vwap=80.0, ema9=70.0, ema20=75.0,
        ema200=72.0, atr14=2.0,
    ))
    direction, _, _, _ = scanner._direction_and_structure(
        history(), 3.0, ScannerConfig()
    )
    assert direction == "SHORT"


def test_cash_scanner_rejects_short_below_vwap_but_above_ema200(monkeypatch):
    from types import SimpleNamespace
    import backend.app.strategy.scanner as scanner

    monkeypatch.setattr(scanner, "calculate_snapshot", lambda _: SimpleNamespace(
        close=69.0, vwap=80.0, ema9=70.0, ema20=75.0,
        ema200=65.0, atr14=2.0,
    ))
    direction, _, _, _ = scanner._direction_and_structure(
        history(), 3.0, ScannerConfig()
    )
    assert direction is None
