"""Turn a period of the URL into dates: "2031-02", "2031" or the last months, "3m"."""

import re
from calendar import monthrange
from datetime import date

from .dates import MONTHS, format_month

LAST_MONTHS = {"3m": 3, "6m": 6, "12m": 12}


def shift_month(month: str, months: int) -> str:
    """Return another month: "2031-01" and -1 give "2030-12"."""
    year, number = map(int, month.split("-"))
    index = year * 12 + number - 1 + months
    return f"{index // 12:04}-{index % 12 + 1:02}"


def month_of(day: date) -> str:
    return day.isoformat()[:7]


def is_month(period: str) -> bool:
    return re.fullmatch(r"[0-9]{4}-[0-9]{2}", period) is not None


def month_end(month: str) -> date:
    year, number = map(int, month.split("-"))
    return date(year, number, monthrange(year, number)[1])


def period_dates(period: str, today: date) -> tuple[str, str]:
    """Return the first and the last day. The last months include the month of today."""
    if period in LAST_MONTHS:
        last = month_of(today)
        first = shift_month(last, 1 - LAST_MONTHS[period])
    elif is_month(period):
        first = last = period
    else:
        first, last = f"{period}-01", f"{period}-12"
    return f"{first}-01", month_end(last).isoformat()


def format_period(period: str) -> str:
    if period in LAST_MONTHS:
        return f"Últimos {LAST_MONTHS[period]} meses"
    return format_month(period) if is_month(period) else f"Año {period}"


def format_days(first: date, last: date) -> str:
    """Name a part of a month, or the complete month: "del 1 al 9 de enero" or "en enero"."""
    name = MONTHS[first.month - 1].lower()
    if last == month_end(month_of(first)):
        return f"en {name}"
    if last.day == 1:
        return f"el 1 de {name}"
    return f"del 1 al {last.day} de {name}"
