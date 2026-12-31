import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.money import AmountError, format_amount, parse_amount, parse_typed_amount, possible_marks

CENTS = st.integers(min_value=-(10**11), max_value=10**11)


@pytest.mark.parametrize(
    ("text", "mark", "cents"),
    [
        ("1.234,56", ",", 123456),
        ("1,234.56", ".", 123456),
        ("-12,3", ",", -1230),
        ("+7", ",", 700),
        ("1.234.567,00 €", ",", 123456700),
        ("12,34-", ",", -1234),
        ("(12.34)", ".", -1234),
        ("\N{MINUS SIGN}5,00\N{NO-BREAK SPACE}EUR", ",", -500),
        ("1.234", ",", 123400),
        ("-0.50000", ".", -50),
    ],
)
def test_parses_text(text, mark, cents):
    assert parse_amount(text, mark) == cents


@pytest.mark.parametrize(
    ("value", "cents"), [(3, 300), (-2.5, -250), (0.1 + 0.2, 30), (0.28999999999999998, 29)]
)
def test_parses_numeric_cells(value, cents):
    assert parse_amount(value) == cents


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("12,345", "tiene más de dos decimales"),
        (1.005, "tiene más de dos decimales"),
        ("1.23,45", "no es un importe"),
        ("12.34", "no es un importe"),
        ("abc", "no es un importe"),
        ("", "no es un importe"),
        ("--5", "no es un importe"),
        ("١٢", "no es un importe"),
        (True, "no es un importe"),
        (None, "no es un importe"),
        (float("nan"), "no es un importe"),
        (float("inf"), "no es un importe"),
    ],
)
def test_rejects_what_is_not_an_amount(value, message):
    with pytest.raises(AmountError) as error:
        parse_amount(value, ",")
    assert str(error.value) == message


@pytest.mark.parametrize(
    ("values", "marks"),
    [
        (["1.234,56"], [","]),
        (["12.34", "5"], ["."]),
        (["1.234", "2.500"], [",", "."]),
        (["1.234", "2,5"], [","]),
        (["5", "-7"], [","]),
        ([5, -2.5, None], [","]),
        (["1,5", "1.5"], []),
    ],
)
def test_finds_the_decimal_mark(values, marks):
    assert possible_marks(values) == marks


@pytest.mark.parametrize(
    ("typed", "cents"), [("1.234", 123400), ("12.5", 1250), ("12,5", 1250), ("1,234.56", 123456)]
)
def test_typed_amounts_use_any_mark(typed, cents):
    assert parse_typed_amount(typed) == cents


def test_formats_amounts():
    assert format_amount(-123456) == "-1.234,56\N{NO-BREAK SPACE}€"
    assert format_amount(5) == "0,05\N{NO-BREAK SPACE}€"


@given(CENTS)
def test_format_and_parse_round_trip(cents):
    assert parse_amount(format_amount(cents), ",") == cents


@given(CENTS)
def test_numeric_cells_round_trip(cents):
    assert parse_amount(cents / 100) == cents


def test_zero_has_no_sign():
    assert format_amount(0) == "0,00\N{NO-BREAK SPACE}€"
