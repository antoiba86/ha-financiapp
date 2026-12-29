"""Give meaning to the rows of an extract. Nothing is saved here."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from ..dates import DateError, detect_date_format, parse_date
from ..money import AmountError, DecimalMark, parse_amount, possible_marks
from .columns import find_header, guess_columns, is_complete, signature
from .readers import Table

AMOUNT_ROLES = ("amount", "debit", "credit", "balance", "fee", "tax")
DESCRIPTION_ROLES = ("description", "details", "notes")


@dataclass(frozen=True)
class Layout:
    """How to read a file. The user can correct it, and it is saved for the next file."""

    header_row: int
    columns: dict[str, int]
    date_format: str
    decimal_mark: DecimalMark


@dataclass(frozen=True)
class ExtractRow:
    line: int
    booked_on: date
    value_on: date | None
    amount_cents: int
    balance_cents: int | None
    raw_description: str
    bank_id: str | None = None
    bank_type: str | None = None
    name: str | None = None
    mcc: str | None = None
    fee_cents: int = 0
    tax_cents: int = 0

    @property
    def moved_cents(self) -> int:
        """The money that reached or left the account. Trade Republic gives the tax apart."""
        return self.amount_cents + self.tax_cents


@dataclass(frozen=True)
class RowError:
    line: int
    message: str


@dataclass(frozen=True)
class Extract:
    rows: list[ExtractRow] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)


class LayoutError(ValueError):
    """The layout cannot be detected, so the user must assign the columns."""


class AmbiguousAmountsError(LayoutError):
    """The amounts fit both decimal marks, so the user must choose one."""


def amount_marks(table: Table, header_row: int, columns: dict[str, int]) -> list[DecimalMark]:
    """Return the decimal marks that fit the amounts. Two marks mean that the user must choose."""
    return possible_marks(
        _cell(row, columns, role)
        for row in table.rows[header_row + 1 :]
        for role in AMOUNT_ROLES
        if role in columns
    )


def guess_date_format(table: Table, header_row: int, columns: dict[str, int]) -> str:
    return detect_date_format(
        _cell(row, columns, "booked_on") for row in table.rows[header_row + 1 :]
    )


def detect_layout(table: Table) -> Layout:
    header_row = find_header(table.rows)
    if header_row is None:
        raise LayoutError("No se reconocen las columnas del archivo.")
    columns = guess_columns(table.rows[header_row])
    marks = amount_marks(table, header_row, columns)
    if len(marks) > 1:
        raise AmbiguousAmountsError(
            "No está claro si los importes usan coma o punto para los decimales."
        )
    # With no mark that fits every amount, the rows that do not fit are shown as errors.
    return Layout(
        header_row,
        columns,
        guess_date_format(table, header_row, columns),
        marks[0] if marks else ",",
    )


def layout_signature(table: Table, layout: Layout) -> str:
    return signature(table.rows[layout.header_row])


def parse_extract(table: Table, layout: Layout, currency: str = "EUR") -> Extract:
    if not is_complete(layout.columns):
        raise LayoutError("Faltan columnas: fecha, concepto o importe.")
    extract = Extract()
    for index, row in enumerate(table.rows[layout.header_row + 1 :], layout.header_row + 2):
        if all(_is_blank(cell) for cell in row):
            continue
        try:
            extract.rows.append(_parse_row(index, row, layout, currency))
        except ValueError as error:
            extract.errors.append(RowError(index, str(error)))
    return extract


def _is_blank(cell: object) -> bool:
    return cell is None or (isinstance(cell, str) and not cell.strip())


def _cell(row: Sequence[object], columns: dict[str, int], role: str) -> object:
    index = columns.get(role)
    if index is None or index >= len(row) or _is_blank(row[index]):
        return None
    return row[index]


def _parse_row(line: int, row: Sequence[object], layout: Layout, currency: str) -> ExtractRow:
    columns = layout.columns

    def text(role: str) -> str | None:
        cell = _cell(row, columns, role)
        if isinstance(cell, float) and cell.is_integer():
            cell = int(cell)
        return None if cell is None else str(cell)

    def day(role: str, label: str) -> date | None:
        cell = _cell(row, columns, role)
        if cell is None:
            return None
        try:
            return parse_date(cell, layout.date_format)
        except DateError as error:
            raise ValueError(f"{label}: {error}.") from None

    def cents(role: str, label: str) -> int | None:
        cell = _cell(row, columns, role)
        if cell is None:
            return None
        try:
            return parse_amount(cell, layout.decimal_mark)
        except AmountError as error:
            raise ValueError(f"{label}: {error}.") from None

    booked_on = day("booked_on", "Fecha")
    if booked_on is None:
        raise ValueError("Falta la fecha.")
    amount = cents("amount", "Importe")
    if "amount" not in columns:
        debit, credit = cents("debit", "Cargo"), cents("credit", "Abono")
        # Banks write a charge with or without a minus sign.
        if debit is not None or credit is not None:
            amount = (credit or 0) - abs(debit or 0)
    if amount is None:
        raise ValueError("Falta el importe.")
    description = " | ".join(part for role in DESCRIPTION_ROLES if (part := text(role)) is not None)
    if not description:
        raise ValueError("Falta el concepto.")
    row_currency = (text("currency") or currency).strip().upper()
    if row_currency != currency:
        raise ValueError(f"La divisa es {row_currency} y la cuenta usa {currency}.")
    return ExtractRow(
        line=line,
        booked_on=booked_on,
        value_on=day("value_on", "Fecha valor"),
        amount_cents=amount,
        balance_cents=cents("balance", "Saldo"),
        raw_description=description,
        bank_id=text("bank_id"),
        bank_type=text("bank_type"),
        name=text("name"),
        mcc=text("mcc"),
        fee_cents=cents("fee", "Comisión") or 0,
        tax_cents=cents("tax", "Impuestos") or 0,
    )
