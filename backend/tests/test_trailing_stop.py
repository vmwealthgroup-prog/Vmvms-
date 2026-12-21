import pytest

from backend.app.strategy.risk import TradeDirection
from backend.app.strategy.trailing_stop import (
    TrailingStopConfig, calculate_trailing_stop,
)


def test_long_trailing_stop_activates_after_one_r_and_tightens():
    result = calculate_trailing_stop(
        direction=TradeDirection.LONG, entry_price=100, initial_stop=95,
        current_stop=95, favorable_extreme=112, atr=3, tick_size=.05,
    )
    assert result.active
    assert result.changed
    assert result.proposed_stop == pytest.approx(106)
    assert result.proposed_stop > 95


def test_short_trailing_stop_activates_and_tightens():
    result = calculate_trailing_stop(
        direction=TradeDirection.SHORT, entry_price=100, initial_stop=105,
        current_stop=105, favorable_extreme=88, atr=3, tick_size=.05,
    )
    assert result.active
    assert result.changed
    assert result.proposed_stop == pytest.approx(94)
    assert result.proposed_stop < 105


def test_trailing_stop_does_not_activate_before_threshold():
    result = calculate_trailing_stop(
        direction=TradeDirection.LONG, entry_price=100, initial_stop=95,
        current_stop=95, favorable_extreme=104, atr=1, tick_size=.05,
        config=TrailingStopConfig(activation_r=1, atr_multiple=2),
    )
    assert not result.active
    assert not result.changed
    assert result.proposed_stop == 95


def test_trailing_stop_never_loosens_existing_long_stop():
    result = calculate_trailing_stop(
        direction=TradeDirection.LONG, entry_price=100, initial_stop=95,
        current_stop=108, favorable_extreme=112, atr=3, tick_size=.05,
    )
    assert result.active
    assert not result.changed
    assert result.proposed_stop == 108


def test_trailing_stop_never_loosens_existing_short_stop():
    result = calculate_trailing_stop(
        direction=TradeDirection.SHORT, entry_price=100, initial_stop=105,
        current_stop=92, favorable_extreme=88, atr=3, tick_size=.05,
    )
    assert result.active
    assert not result.changed
    assert result.proposed_stop == 92


@pytest.mark.parametrize("kwargs", [
    {"entry_price": True},
    {"initial_stop": float("nan")},
    {"current_stop": float("inf")},
    {"favorable_extreme": 0},
    {"atr": float("nan")},
    {"tick_size": 0},
])
def test_trailing_stop_rejects_invalid_inputs(kwargs):
    args = dict(
        direction=TradeDirection.LONG, entry_price=100, initial_stop=95,
        current_stop=95, favorable_extreme=112, atr=3, tick_size=.05,
    )
    args.update(kwargs)
    with pytest.raises(ValueError):
        calculate_trailing_stop(**args)


def test_trailing_stop_rejects_invalid_long_geometry():
    with pytest.raises(ValueError, match="LONG"):
        calculate_trailing_stop(
            direction=TradeDirection.LONG, entry_price=100, initial_stop=105,
            current_stop=105, favorable_extreme=112, atr=3, tick_size=.05,
        )
