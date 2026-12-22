import pytest
from backend.app.market_data.instruments import parse_instrument_rows

def row(**overrides):
    values = {
        "tradingsymbol": "RELIANCE-EQ",
        "exchange": "NSE",
        "instrument_type": "EQ",
        "lot_size": "1",
        "tick_size": "0.05",
    }
    values.update(overrides)
    return values

@pytest.mark.parametrize("lot_size", ["1.5", "nan", "inf", "0", "-2"])
def test_rejects_invalid_equity_lot_sizes(lot_size):
    with pytest.raises(ValueError, match="numeric|lot size"):
        parse_instrument_rows([row(lot_size=lot_size)])

@pytest.mark.parametrize("precision", ["1.5", "-1", "9", "nan"])
def test_rejects_invalid_precision(precision):
    with pytest.raises(ValueError, match="numeric"):
        parse_instrument_rows([row(precision=precision, dticksize="5")])

def test_accepts_integer_lot_size_and_valid_precision():
    values = row(lot_size="25", precision="2", dticksize="5")
    # The vendor-scaled field must win even if a normalized alias is present.
    result = parse_instrument_rows([values])
    assert result[0].lot_size == 25
    assert result[0].tick_size == 0.05


@pytest.mark.parametrize("active", ["unknown", "enabled", "2", "null", ""])
def test_rejects_unknown_instrument_active_flags(active):
    with pytest.raises(ValueError, match="Invalid active flag"):
        parse_instrument_rows([row(active=active)])


@pytest.mark.parametrize(
    ("active", "expected"),
    [("true", True), ("1", True), ("yes", True), ("false", False),
     ("0", False), ("no", False), ("inactive", False)],
)
def test_parses_explicit_instrument_active_flags(active, expected):
    parsed = parse_instrument_rows([row(active=active)])
    assert parsed[0].active is expected
