from datetime import datetime, timedelta, timezone

import pytest

from backend.app.market_data.models import Candle
from backend.app.market_data.replay import load_candle_csv, replay_completed_candles


def candle(index: int, *, symbol: str = "RELIANCE") -> Candle:
    return Candle(
        symbol=symbol,
        timestamp=datetime(2026, 12, 1, 9, 15, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        + timedelta(minutes=5 * index),
        open=100 + index, high=102 + index, low=99 + index,
        close=101 + index, volume=1000 + index,
    )


def test_replay_exposes_only_current_and_past_candles():
    candles = [candle(i) for i in range(4)]
    steps = list(replay_completed_candles(candles))
    assert [step.index for step in steps] == [0, 1, 2, 3]
    assert [len(step.history) for step in steps] == [1, 2, 3, 4]
    assert steps[1].history[-1] == candles[1]
    assert candles[2] not in steps[1].history


def test_replay_rejects_mixed_symbols():
    with pytest.raises(ValueError, match="one symbol"):
        list(replay_completed_candles([candle(0), candle(1, symbol="TCS")]))


def test_csv_loader_reads_valid_completed_candles(tmp_path):
    path = tmp_path / "candles.csv"
    path.write_text(
        "symbol,timestamp,open,high,low,close,volume,timeframe,complete\n"
        "RELIANCE,2026-12-01T09:15:00+05:30,100,102,99,101,1000,5m,true\n"
        "RELIANCE,2026-12-01T09:20:00+05:30,101,103,100,102,1100,5m,true\n",
        encoding="utf-8",
    )
    loaded = load_candle_csv(path)
    assert len(loaded) == 2
    assert loaded[0].symbol == "RELIANCE"


@pytest.mark.parametrize("timestamp", [
    "2026-12-01T09:16:00+05:30",
    "2026-12-01T09:15:00",
])
def test_csv_loader_rejects_unaligned_or_timezone_naive_timestamps(tmp_path, timestamp):
    path = tmp_path / "bad.csv"
    path.write_text(
        "symbol,timestamp,open,high,low,close,volume\n"
        f"RELIANCE,{timestamp},100,102,99,101,1000\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_candle_csv(path)


def test_csv_loader_rejects_incomplete_candles(tmp_path):
    path = tmp_path / "incomplete.csv"
    path.write_text(
        "symbol,timestamp,open,high,low,close,volume,complete\n"
        "RELIANCE,2026-12-01T09:15:00+05:30,100,102,99,101,1000,false\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Incomplete"):
        load_candle_csv(path)


def test_csv_loader_rejects_out_of_order_rows(tmp_path):
    path = tmp_path / "order.csv"
    path.write_text(
        "symbol,timestamp,open,high,low,close,volume\n"
        "RELIANCE,2026-12-01T09:20:00+05:30,100,102,99,101,1000\n"
        "RELIANCE,2026-12-01T09:15:00+05:30,100,102,99,101,1000\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="chronological"):
        load_candle_csv(path)


@pytest.mark.parametrize(
    "bad_candle",
    [
        None,
        object(),
        Candle(
            "", datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc),
            100, 102, 99, 101, 1000,
        ),
        Candle(
            "RELIANCE", "not-a-datetime",
            100, 102, 99, 101, 1000,
        ),
        Candle(
            "RELIANCE", datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc),
            "100", 102, 99, 101, 1000,
        ),
        Candle(
            "RELIANCE", datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc),
            True, 102, 99, 101, 1000,
        ),
        Candle(
            "RELIANCE", datetime(2026, 12, 1, 9, 15, tzinfo=timezone.utc),
            100, 102, 99, 101, 1000, complete=1,
        ),
    ],
)
def test_replay_rejects_malformed_candle_fields(bad_candle):
    with pytest.raises(ValueError):
        list(replay_completed_candles([bad_candle]))
