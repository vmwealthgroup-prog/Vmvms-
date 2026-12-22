from backend.app.strategy.config_store import StrategyConfigStore


def test_strategy_config_store_persists_and_replaces_single_configuration(tmp_path):
    path = str(tmp_path / "strategy.sqlite3")
    store = StrategyConfigStore(path)
    assert store.get() is None
    first = {"symbol": "RELIANCE", "execution_destination": "PAPER"}
    assert store.save(first) == first
    reopened = StrategyConfigStore(path)
    assert reopened.get() == first
    second = {"symbol": "NIFTY", "execution_destination": "BROKER"}
    assert reopened.save(second) == second
    assert StrategyConfigStore(path).get() == second


def test_strategy_config_store_rejects_non_json_values(tmp_path):
    store = StrategyConfigStore(str(tmp_path / "strategy.sqlite3"))
    import pytest
    with pytest.raises((TypeError, ValueError)):
        store.save({"bad": float("nan")})
