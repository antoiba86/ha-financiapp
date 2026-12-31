"""Read a ticket that a program sends as JSON.

The names of the fields must be right, because a mistake there is a mistake in the program. A value
can come from a model, so a value that the app cannot read stays empty and the user reviews it.
"""

import json
from decimal import Decimal, InvalidOperation
from typing import Any

from ..money import AmountError, parse_amount, parse_typed_amount
from .reading import MAX_ITEMS, MAX_NAME_LENGTH, PAYMENTS, UNITS, Item, Ticket, read_date, read_time

FIELDS = ("merchant", "date", "time", "total", "card_amount", "payment_method", "items")
ITEM_FIELDS = ("name", "total", "quantity", "unit", "unit_price")
# These are not part of the ticket. "content" is its photo.
FILE_FIELDS = ("filename", "content")
MAX_NUMBER = 10**11


class DataError(ValueError):
    """The message names the field that is wrong."""


def has_data(body: dict[str, Any]) -> bool:
    return any(key not in FILE_FIELDS for key in body)


def read_data(body: dict[str, Any]) -> tuple[Ticket, list[str]]:
    """Return the ticket and the names of the values that nobody can read."""
    _check_fields(body, (*FIELDS, *FILE_FIELDS), "")
    lines = body.get("items") or []
    if not isinstance(lines, list) or len(lines) > MAX_ITEMS:
        raise DataError(f"«items» debe ser una lista de {MAX_ITEMS} productos como máximo.")
    unread: list[str] = []
    fields = _Fields(body, "", unread)
    total, card = fields.amount("total"), fields.amount("card_amount")
    payment = fields.choice("payment_method", PAYMENTS)
    if card is None and payment == "card" and "card_amount" not in unread:
        card = total
    ticket = Ticket(
        merchant=fields.text("merchant"),
        purchased_on=fields.keep("date", read_date(body.get("date"))),
        purchased_at=fields.keep("time", read_time(body.get("time"))),
        total_cents=total,
        card_cents=card,
        payment_method=payment,
        items=tuple(_item(line, f"items[{index}].", unread) for index, line in enumerate(lines)),
    )
    return ticket, unread


def as_file(body: dict[str, Any]) -> bytes:
    """Return the data as a file, so that the app keeps it and finds it when it comes again."""
    return json.dumps(body, ensure_ascii=False, indent=1, sort_keys=True).encode()


def _item(line: object, place: str, unread: list[str]) -> Item:
    if not isinstance(line, dict):
        raise DataError(f"«{place[:-1]}» no es un producto.")
    _check_fields(line, ITEM_FIELDS, place)
    fields = _Fields(line, place, unread)
    name = fields.text("name") or "Producto"
    return Item(
        raw_name=name,
        name=name,
        total_cents=fields.amount("total"),
        quantity_milli=fields.quantity("quantity"),
        unit=fields.choice("unit", UNITS),
        unit_price_cents=fields.amount("unit_price"),
    )


def _check_fields(values: dict[str, Any], known: tuple[str, ...], place: str) -> None:
    for key in values:
        if key not in known:
            raise DataError(f"No conocemos «{place}{key}».")


class _Fields:
    """Read values, and note the name of each one that is there but has no meaning."""

    def __init__(self, values: dict[str, Any], place: str, unread: list[str]) -> None:
        self._values = values
        self._place = place
        self._unread = unread

    def keep[T](self, key: str, value: T | None) -> T | None:
        given = self._values.get(key)
        empty = given is None or (isinstance(given, str) and not given.strip())
        if value is None and not empty:
            self._unread.append(self._place + key)
        return value

    def text(self, key: str) -> str | None:
        value = self._values.get(key)
        text = " ".join(value.split())[:MAX_NAME_LENGTH] if isinstance(value, str) else ""
        return self.keep(key, text or None)

    def choice(self, key: str, allowed: tuple[str, ...]) -> str | None:
        value = self._values.get(key)
        return self.keep(key, value if isinstance(value, str) and value in allowed else None)

    def amount(self, key: str) -> int | None:
        value = self._values.get(key)
        try:
            cents = parse_typed_amount(value) if isinstance(value, str) else parse_amount(value)
        except AmountError:
            return self.keep(key, None)
        return self.keep(key, cents if abs(cents) <= MAX_NUMBER else None)

    def quantity(self, key: str) -> int | None:
        """Return thousandths."""
        try:
            # str() of a number of JSON gives the digits that the program wrote.
            milli = Decimal(str(self._values.get(key)).strip().replace(",", ".")) * 1000
            valid = 0 < milli <= MAX_NUMBER and milli == int(milli)
        except InvalidOperation:
            valid = False
        return self.keep(key, int(milli) if valid else None)
