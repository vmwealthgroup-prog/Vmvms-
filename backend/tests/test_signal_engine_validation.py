import pytest

from backend.app.strategy.signal_engine import evaluate_momentum_pullback


@pytest.mark.parametrize("rvol", [float("nan"), float("inf"), float("-inf"), True, "2.5"])
def test_signal_engine_rejects_invalid_rvol(rvol):
    with pytest.raises(ValueError, match="rvol"):
        evaluate_momentum_pullback([], rvol=rvol)


@pytest.mark.parametrize("minimum_rvol", [float("nan"), float("inf"), 0, -1, True])
def test_signal_engine_rejects_invalid_minimum_rvol(minimum_rvol):
    with pytest.raises(ValueError, match="minimum_rvol"):
        evaluate_momentum_pullback([], rvol=2.5, minimum_rvol=minimum_rvol)
