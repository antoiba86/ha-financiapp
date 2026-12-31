"""Parse and format amounts of money. Every amount is an integer number of cents."""

import re
from collections.abc import Iterable
from decimal import Decimal
from typing import Literal

DecimalMark = Literal[",", "."]
MARKS: tuple[DecimalMark, DecimalMark] = (",", ".")

_CURRENCY = re.compile(r"€|\bEUR\b", re.IGNORECASE)
_SPACES = re.compile(r"\s+")


class AmountError(ValueError):
    """The value is not an amount in the expected format."""


def _split_sign(text: str) -> tuple[int, str]:
    """Return the sign and the digits with their separators."""
    text = _SPACES.sub("", _CURRENCY.sub("", text)).replace("\N{MINUS SIGN}", "-")
    if text.startswith("(") and text.endswith(")"):
        return -1, text[1:-1]
    if text.startswith(("-", "+")):
        return (-1 if text[0] == "-" else 1), text[1:]
    if text.endswith("-"):
        return -1, text[:-1]
    return 1, text


def _digits(text: str, mark: DecimalMark) -> tuple[str, str] | None:
    """Split into whole and decimal digits, or return None if the format does not match."""
    thousands = "." if mark == "," else ","
    pattern = rf"([0-9]{{1,3}}(?:\{thousands}[0-9]{{3}})+|[0-9]+)(?:\{mark}([0-9]+))?"
    match = re.fullmatch(pattern, text)
    if match is None:
        return None
    return match[1].replace(thousands, ""), match[2] or ""


def parse_amount(value: object, mark: DecimalMark = ",") -> int:
    """Return cents. `mark` is the decimal mark of text; numeric cells do not use it."""
    if isinstance(value, bool) or value is None:
        raise AmountError("no es un importe")
    if isinstance(value, int):
        return value * 100
    if isinstance(value, float):
        # A spreadsheet stores 0.29 as 0.28999999999999998, so round far below one cent.
        if not abs(value) < 1e12:
            raise AmountError("no es un importe")
        cents = round(Decimal(repr(value)), 6) * 100
        if cents != cents.to_integral_value():
            raise AmountError("tiene más de dos decimales")
        return int(cents)
    sign, text = _split_sign(str(value))
    digits = _digits(text, mark)
    if digits is None:
        raise AmountError("no es un importe")
    whole, decimals = digits
    if decimals[2:].strip("0"):
        raise AmountError("tiene más de dos decimales")
    return sign * (int(whole) * 100 + int(decimals[:2].ljust(2, "0")))


def possible_marks(values: Iterable[object]) -> list[DecimalMark]:
    """Return the decimal marks that fit every text amount.

    Two marks mean that the file is ambiguous and the user must choose, unless no amount
    has a separator. No marks mean that some text is not an amount in any format.
    """
    texts = [_split_sign(value)[1] for value in values if isinstance(value, str) and value.strip()]
    texts = [text for text in texts if "." in text or "," in text]
    if not texts:
        return [","]
    return [mark for mark in MARKS if all(_digits(text, mark) for text in texts)]


def parse_typed_amount(text: str) -> int:
    """Return the cents of an amount that the user writes, with any decimal mark.

    With "1.234", both marks are possible. The first one is the Spanish one.
    """
    return parse_amount(text, next(iter(possible_marks([text])), ","))


def format_amount(cents: int) -> str:
    """Format cents for the interface, for example `-1.234,56 €`."""
    whole, rest = divmod(abs(cents), 100)
    grouped = f"{whole:,}".replace(",", ".")
    return f"{'-' if cents < 0 else ''}{grouped},{rest:02d}\N{NO-BREAK SPACE}€"
