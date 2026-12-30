"""Parse and format dates."""

from collections.abc import Iterable
from datetime import date, datetime

DATE_FORMATS = ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y", "%Y/%m/%d", "%d/%m/%y")

MONTHS = (
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre",
    "Octubre", "Noviembre", "Diciembre",
)  # fmt: skip


class DateError(ValueError):
    """The value is not a date in the expected format."""


def parse_date(value: object, date_format: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.strptime(str(value).strip(), date_format)
    except ValueError:
        raise DateError("no es una fecha") from None


def detect_date_format(values: Iterable[object]) -> str:
    """Return the format that fits the most text dates."""
    texts = [value for value in values if isinstance(value, str) and value.strip()]

    def matches(date_format: str) -> int:
        count = 0
        for text in texts:
            try:
                parse_date(text, date_format)
            except DateError:
                continue
            count += 1
        return count

    return max(DATE_FORMATS, key=matches)


def today() -> date:
    """Return the local date. The tests replace it."""
    return datetime.now().astimezone().date()


def format_date(value: date) -> str:
    return value.strftime("%d/%m/%Y")


def format_month(value: str) -> str:
    """Turn "2031-02" into "Febrero 2031"."""
    year, month = value.split("-")
    return f"{MONTHS[int(month) - 1]} {year}"
