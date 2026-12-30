"""Find the header row of an extract and the meaning of its columns."""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date

from ..dates import format_date

HEADER_SEARCH_ROWS = 40
MIN_HEADER_CELLS = 3

# Column names in normal form: no accents, lower case, words separated by one space.
NAMES: dict[str, tuple[str, ...]] = {
    "booked_on": (
        "fecha", "fecha operacion", "f operacion", "fecha contable", "f contable",
        "fecha movimiento", "date", "booking date",
    ),
    "value_on": ("f valor", "fecha valor", "fecha de valor", "value date"),
    "description": ("concepto", "descripcion", "detalle", "description"),
    "details": ("movimiento",),
    "notes": ("observaciones",),
    "amount": ("importe", "importe eur", "cantidad", "amount"),
    "debit": ("cargo", "cargos", "debe", "debit"),
    "credit": ("abono", "abonos", "haber", "credit"),
    "balance": ("saldo", "disponible", "balance"),
    "currency": ("divisa", "moneda", "currency"),
    "bank_id": ("transaction id",),
    "bank_type": ("type",),
    "name": ("name",),
    "mcc": ("mcc code",),
    "fee": ("fee",),
    "tax": ("tax",),
}  # fmt: skip
_ROLES = {name: role for role, names in NAMES.items() for name in names}


def normalise(value: object) -> str:
    text = unicodedata.normalize("NFKD", "" if value is None else str(value))
    text = "".join(char for char in text if not unicodedata.combining(char)).lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def guess_columns(header: Sequence[object]) -> dict[str, int]:
    """Map each known role to its first matching column."""
    columns: dict[str, int] = {}
    for index, cell in enumerate(header):
        role = _ROLES.get(normalise(cell))
        if role is not None:
            columns.setdefault(role, index)
    return columns


def is_complete(columns: dict[str, int]) -> bool:
    has_amount = "amount" in columns or {"debit", "credit"} <= columns.keys()
    return "booked_on" in columns and "description" in columns and has_amount


def find_header(rows: Sequence[Sequence[object]]) -> int | None:
    """Return the index of the header row, or None if no row has the needed columns."""
    best: tuple[int, int] | None = None
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        columns = guess_columns(row)
        if is_complete(columns) and (best is None or len(columns) > best[0]):
            best = (len(columns), index)
    return None if best is None else best[1]


def signature(header: Sequence[object]) -> str:
    """Identify a file layout by its header, to find its saved profile."""
    return "|".join(normalise(cell) for cell in header).strip("|")


def short_text(cell: object) -> str:
    if isinstance(cell, date):
        return format_date(cell)
    text = "" if cell is None else str(cell).strip()
    return text if len(text) <= 30 else text[:29] + "…"


def header_choices(rows: Sequence[Sequence[object]]) -> dict[int, str]:
    """Return the rows that can be the header, with their first cells."""
    choices = {}
    for index, row in enumerate(rows[:HEADER_SEARCH_ROWS]):
        cells = [text for cell in row if (text := short_text(cell))]
        if len(cells) >= MIN_HEADER_CELLS:
            choices[index] = f"Fila {index + 1}: {', '.join(cells[:4])}"
    return choices
