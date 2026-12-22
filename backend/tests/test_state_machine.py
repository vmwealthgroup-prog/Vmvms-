from datetime import datetime, timedelta, timezone

import pytest

from backend.app.strategy.signal_engine import SignalSide, StrategySignal
from backend.app.strategy.state_machine import (
    SignalLifecycle, SignalLifecycleStatus,
)


START = datetime(2026, 12, 21, 4, 0, tzinfo=timezone.utc)


def signal(symbol="RELIANCE", minute=0):
    stamp = START + timedelta(minutes=minute)
    return StrategySignal(
        symbol=symbol, side=SignalSide.BUY, candle_timestamp=stamp.isoformat(),
        trigger_price=101, invalidation_price=99, rvol=2.5,
        reason="closed 5m confirmation",
    )


def test_register_is_idempotent_for_same_signal():
    lifecycle = SignalLifecycle()
    first = lifecycle.register(signal())
    second = lifecycle.register(signal())
    assert first == second
    assert len(lifecycle.snapshot()) == 1


def test_active_signal_blocks_second_signal_for_same_symbol():
    lifecycle = SignalLifecycle()
    lifecycle.register(signal())
    with pytest.raises(ValueError, match="already exists"):
        lifecycle.register(signal(minute=5))


def test_signal_expires_after_two_five_minute_bars():
    lifecycle = SignalLifecycle()
    record = lifecycle.register(signal())
    assert lifecycle.expire(START + timedelta(minutes=10)) == []
    assert lifecycle.expire(START + timedelta(minutes=10, seconds=1)) == [record.signal_id]
    assert lifecycle.get(record.signal_id).status is SignalLifecycleStatus.EXPIRED


def test_consumed_signal_cannot_be_consumed_twice():
    lifecycle = SignalLifecycle()
    record = lifecycle.register(signal())
    consumed = lifecycle.consume(record.signal_id, now=START + timedelta(minutes=1))
    assert consumed.status is SignalLifecycleStatus.CONSUMED
    with pytest.raises(ValueError, match="expired, or already consumed"):
        lifecycle.consume(record.signal_id, now=START + timedelta(minutes=2))


def test_snapshot_restore_preserves_lifecycle_and_deduplication():
    lifecycle = SignalLifecycle()
    record = lifecycle.register(signal())
    restored = SignalLifecycle.restore(lifecycle.snapshot())
    assert restored.get(record.signal_id) == record
    assert restored.register(signal()) == record


def test_lifecycle_rejects_naive_timestamps_and_invalid_stop_geometry():
    lifecycle = SignalLifecycle()
    bad_time = StrategySignal(
        "RELIANCE", SignalSide.BUY, "2026-12-21T04:00:00",
        101, 99, 2.5, "test",
    )
    with pytest.raises(ValueError, match="timezone-aware"):
        lifecycle.register(bad_time)
    bad_stop = StrategySignal(
        "RELIANCE", SignalSide.BUY, START.isoformat(),
        101, 102, 2.5, "test",
    )
    with pytest.raises(ValueError, match="below trigger"):
        lifecycle.register(bad_stop)


@pytest.mark.parametrize("kwargs", [
    {"ttl_bars": True}, {"ttl_bars": 0}, {"ttl_bars": 1.5},
    {"bar_minutes": True}, {"bar_minutes": 1},
])
def test_lifecycle_rejects_invalid_configuration(kwargs):
    with pytest.raises(ValueError):
        SignalLifecycle(**kwargs)


@pytest.mark.parametrize("field,value", [
    ("trigger_price", float("nan")),
    ("invalidation_price", float("inf")),
    ("rvol", float("nan")),
    ("trigger_price", "101"),
])
def test_restore_rejects_non_numeric_or_non_finite_signal_values(field, value):
    payload = SignalLifecycle().snapshot()
    lifecycle = SignalLifecycle()
    lifecycle.register(signal())
    payload = lifecycle.snapshot()
    payload[0][field] = value
    with pytest.raises((ValueError, TypeError)):
        SignalLifecycle.restore(payload)


def test_restore_rejects_tampered_expiry_and_extra_fields():
    lifecycle = SignalLifecycle()
    lifecycle.register(signal())
    payload = lifecycle.snapshot()
    payload[0]["expires_at"] = (START + timedelta(minutes=15)).isoformat()
    with pytest.raises(ValueError, match="identity or expiry"):
        SignalLifecycle.restore(payload)
    payload = lifecycle.snapshot()
    payload[0]["unexpected"] = "ignored?"
    with pytest.raises(ValueError, match="fields"):
        SignalLifecycle.restore(payload)


def test_duplicate_signal_identity_with_conflicting_payload_is_rejected():
    lifecycle = SignalLifecycle()
    lifecycle.register(signal())
    conflicting = StrategySignal(
        "RELIANCE", SignalSide.BUY, START.isoformat(),
        102, 99, 2.5, "different trigger",
    )
    with pytest.raises(ValueError, match="Conflicting"):
        lifecycle.register(conflicting)
