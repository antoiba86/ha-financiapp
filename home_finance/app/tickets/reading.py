"""Turn the answer of the model into a ticket, and check it. The model never checks itself."""

import json
import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal

from ..money import AmountError, format_amount, parse_typed_amount
from .model import BadAnswerError

TOLERANCE_CENTS = 2
MAX_AGE_DAYS = 365
MAX_ITEMS = 300
MAX_NAME_LENGTH = 100
ARTICLE_DIGITS = 6
UNITS = ("ud", "kg", "l")
PAYMENTS = ("card", "cash", "other")

_AMOUNT = re.compile(r"-?\s*(?:\d[\d.,]*|[.,]\d+)\s*-?")
_DAY_FIRST = re.compile(r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})(?!\d)")
_YEAR_FIRST = re.compile(r"(?<!\d)(\d{4})[./-](\d{1,2})[./-](\d{1,2})(?!\d)")
_TIME = re.compile(r"(\d{1,2}):(\d{2})")


@dataclass(frozen=True)
class Item:
    raw_name: str
    total_cents: int | None
    quantity_milli: int | None = None
    unit: str | None = None
    unit_price_cents: int | None = None
    name: str = ""

    @property
    def product_cents(self) -> int | None:
        """The quantity by the price."""
        if self.quantity_milli is None or self.unit_price_cents is None:
            return None
        return int((Decimal(self.quantity_milli * self.unit_price_cents) / 1000).quantize(1))


@dataclass(frozen=True)
class Ticket:
    merchant: str | None = None
    purchased_on: date | None = None
    purchased_at: str | None = None
    total_cents: int | None = None
    card_cents: int | None = None
    payment_method: str | None = None
    items: tuple[Item, ...] = field(default=())

    @property
    def sum_cents(self) -> int:
        return sum(item.total_cents or 0 for item in self.items)

    @property
    def adds_up(self) -> bool:
        return (
            self.total_cents is not None
            and bool(self.items)
            and all(item.total_cents is not None for item in self.items)
            and abs(self.sum_cents - self.total_cents) <= TOLERANCE_CENTS
        )


def read_answer(content: str) -> Ticket:
    try:
        answer = json.loads(content)
        lines = answer["items"][:MAX_ITEMS]
        items = tuple(_read_item(line) for line in lines if _text(line["raw_name"]))
        ticket = Ticket(
            merchant=_text(answer["merchant"]),
            purchased_on=read_date(answer["date"]),
            purchased_at=read_time(answer["time"]),
            total_cents=read_amount(answer["total"]),
            card_cents=read_amount(answer["card_amount"]),
            payment_method=_one_of(answer["payment_method"], PAYMENTS),
            items=items,
        )
    except (ValueError, KeyError, TypeError) as error:
        raise BadAnswerError("the answer does not follow the schema") from error
    if ticket.payment_method == "card" and ticket.card_cents is None:
        ticket = replace(ticket, card_cents=ticket.total_cents)
    return repair(ticket)


def repair(ticket: Ticket) -> Ticket:
    """Use the quantity by the price for one line, only if that makes the ticket add up."""
    if ticket.adds_up:
        return ticket
    fixed = []
    for index, item in enumerate(ticket.items):
        cents = item.product_cents
        if cents is not None and cents != item.total_cents:
            items = list(ticket.items)
            items[index] = replace(item, total_cents=cents)
            candidate = replace(ticket, items=tuple(items))
            if candidate.adds_up:
                fixed.append(candidate)
    return fixed[0] if len(fixed) == 1 else ticket


def list_problems(ticket: Ticket, today: date) -> list[str]:
    """Return why the user must look at this ticket. An empty list means that it is right."""
    problems = []
    if not ticket.merchant:
        problems.append("Falta el comercio.")
    if ticket.purchased_on is None:
        problems.append("Falta la fecha.")
    elif ticket.purchased_on > today:
        problems.append("La fecha es posterior a hoy.")
    elif (today - ticket.purchased_on).days > MAX_AGE_DAYS:
        problems.append("La fecha es de hace más de un año.")
    if ticket.total_cents is None:
        problems.append("Falta el total.")
    elif not ticket.items:
        problems.append("Faltan los productos.")
    elif any(item.total_cents is None for item in ticket.items):
        problems.append("Falta el importe de algún producto.")
    elif not ticket.adds_up:
        added, total = format_amount(ticket.sum_cents), format_amount(ticket.total_cents)
        problems.append(f"Los productos suman {added} y el total es {total}.")
    return problems


def read_amount(value: object) -> int | None:
    """Return the cents of a printed amount, for example "12,50-A" or ",00"."""
    match = _AMOUNT.search(value) if isinstance(value, str) else None
    if match is None:
        return None
    text = re.sub(r"\s", "", match[0]).rstrip(".,")
    text = re.sub(r"^(-?)([.,])", r"\g<1>0\2", text)
    try:
        return parse_typed_amount(text)
    except AmountError:
        return None


def read_quantity(value: object) -> int | None:
    """Return thousandths. The last mark is the decimal one, because a weight is "1.250"."""
    match = re.search(r"\d+(?:[.,]\d{1,3})?", value) if isinstance(value, str) else None
    if match is None:
        return None
    return int(Decimal(match[0].replace(",", ".")) * 1000)


def read_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    if match := _YEAR_FIRST.search(value):
        year, month, day = (int(part) for part in match.groups())
    elif match := _DAY_FIRST.search(value):
        day, month, year = (int(part) for part in match.groups())
        year += 2000 if year < 100 else 0
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def read_time(value: object) -> str | None:
    match = _TIME.search(value) if isinstance(value, str) else None
    if match is None or int(match[1]) > 23 or int(match[2]) > 59:
        return None
    return f"{int(match[1]):02d}:{match[2]}"


def _read_item(line: dict[str, object]) -> Item:
    raw_name = _text(line["raw_name"]) or ""
    quantity = read_quantity(line["quantity"])
    return Item(
        raw_name=raw_name,
        name=clean_name(raw_name, quantity),
        total_cents=read_amount(line["total"]),
        quantity_milli=quantity,
        unit=_one_of(line["unit"], UNITS),
        unit_price_cents=read_amount(line["unit_price"]),
    )


def clean_name(raw_name: str, quantity_milli: int | None = None) -> str:
    """Remove the article number or the quantity that some shops print before the name."""
    match = re.match(r"(\d+(?:[.,]\d{1,3})?)\s*[xX]?\s+(?=\S)", raw_name)
    if match and (len(match[1]) >= ARTICLE_DIGITS or read_quantity(match[1]) == quantity_milli):
        return raw_name[match.end() :]
    return raw_name


def _text(value: object) -> str | None:
    text = " ".join(value.split())[:MAX_NAME_LENGTH] if isinstance(value, str) else ""
    return text or None


def _one_of(value: object, allowed: tuple[str, ...]) -> str | None:
    return value if isinstance(value, str) and value in allowed else None
