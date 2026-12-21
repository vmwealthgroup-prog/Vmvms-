from datetime import timedelta
import sqlite3

import pytest

from backend.app.strategy.lifecycle_store import SQLiteSignalLifecycleStore
from backend.app.strategy.state_machine import SignalLifecycle, SignalLifecycleStatus
from backend.tests.test_state_machine import START, signal


def test_sqlite_store_restores_active_signal_and_deduplication(tmp_path):
    path = tmp_path / "signals.sqlite3"
    store = SQLiteSignalLifecycleStore(path)
    lifecycle = SignalLifecycle(ttl_bars=3)
    record = lifecycle.register(signal())
    store.save(lifecycle)

    restored = store.load()
    assert restored.ttl_bars == 3
    assert restored.get(record.signal_id) == record
    assert restored.register(signal()) == record


def test_sqlite_store_persists_consumed_and_expired_states(tmp_path):
    store = SQLiteSignalLifecycleStore(tmp_path / "signals.sqlite3")
    lifecycle = SignalLifecycle()
    consumed = lifecycle.register(signal())
    lifecycle.consume(consumed.signal_id, now=START + timedelta(minutes=1))
    expired = lifecycle.register(signal("INFY", 15))
    lifecycle.expire(START + timedelta(minutes=26))
    store.save(lifecycle)

    restored = store.load()
    assert restored.get(consumed.signal_id).status is SignalLifecycleStatus.CONSUMED
    assert restored.get(expired.signal_id).status is SignalLifecycleStatus.EXPIRED


def test_sqlite_store_returns_empty_registry_before_first_save(tmp_path):
    store = SQLiteSignalLifecycleStore(tmp_path / "signals.sqlite3")
    assert store.load().snapshot() == []


def test_sqlite_store_fails_closed_on_corrupt_snapshot(tmp_path):
    path = tmp_path / "signals.sqlite3"
    store = SQLiteSignalLifecycleStore(path)
    lifecycle = SignalLifecycle()
    lifecycle.register(signal())
    store.save(lifecycle)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE signal_lifecycle_state SET payload = ? WHERE singleton_id = 1",
            ("{not-json",),
        )
    with pytest.raises(ValueError, match="JSON is invalid"):
        store.load()


def test_sqlite_store_fails_closed_on_tampered_snapshot(tmp_path):
    path = tmp_path / "signals.sqlite3"
    store = SQLiteSignalLifecycleStore(path)
    lifecycle = SignalLifecycle()
    lifecycle.register(signal())
    store.save(lifecycle)
    with sqlite3.connect(path) as connection:
        connection.execute(
            "UPDATE signal_lifecycle_state SET ttl_bars = ? WHERE singleton_id = 1",
            (7,),
        )
    with pytest.raises(ValueError, match="identity or expiry"):
        store.load()
