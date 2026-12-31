"""Turn a period of the URL into dates: "2031-02", "2031" or the last months, "3m"."""

import re
from dataclasses import dataclass
from datetime import date, timedelta

from .dates import MONTHS, format_month

LAST_MONTHS = {"3m": 3, "6m": 6, "12m": 12}
# February has 28 days, so a later start is not possible in every month.
MAX_START_DAY = 28
# A month that starts after this day has most of its days in the next calendar month.
LAST_EARLY_DAY = 15


def shift_month(month: str, months: int) -> str:
    """Return another month: "2031-01" and -1 give "2030-12"."""
    year, number = map(int, month.split("-"))
    index = year * 12 + number - 1 + months
    return f"{index // 12:04}-{index % 12 + 1:02}"


def is_month(period: str) -> bool:
    return re.fullmatch(r"[0-9]{4}-[0-9]{2}", period) is not None


@dataclass(frozen=True)
class MonthRule:
    """When a month starts. With day 27, "2031-02" goes from 27 January to 26 February."""

    start_day: int = 1

    @property
    def _offset(self) -> int:
        return 1 if self.start_day > LAST_EARLY_DAY else 0

    def first_day(self, month: str) -> date:
        return date.fromisoformat(f"{shift_month(month, -self._offset)}-{self.start_day:02}")

    def last_day(self, month: str) -> date:
        return self.first_day(shift_month(month, 1)) - timedelta(days=1)

    def month_of(self, day: date) -> str:
        shifted = day - timedelta(days=self.start_day - 1)
        return shift_month(shifted.isoformat()[:7], self._offset)

    @property
    def sql(self) -> str:
        """The month of a transaction, as `month_of` gives it."""
        if self.start_day == 1:
            return "substr(booked_on, 1, 7)"
        return (
            f"substr(date(booked_on, '-{self.start_day - 1} days', 'start of month', "
            f"'+{self._offset} months'), 1, 7)"
        )

    def dates(self, period: str, today: date) -> tuple[str, str]:
        """Return the first and the last day. The last months include the month of today."""
        if period in LAST_MONTHS:
            last = self.month_of(today)
            first = shift_month(last, 1 - LAST_MONTHS[period])
        elif is_month(period):
            first = last = period
        else:
            first, last = f"{period}-01", f"{period}-12"
        return self.first_day(first).isoformat(), self.last_day(last).isoformat()


def format_period(period: str) -> str:
    if period in LAST_MONTHS:
        return f"Últimos {LAST_MONTHS[period]} meses"
    return format_month(period) if is_month(period) else f"Año {period}"


def format_days(first: date, last: date) -> str:
    """Name some days, such as "del 1 al 9 de enero" or "del 27 de enero al 5 de febrero"."""
    first_month, last_month = (MONTHS[day.month - 1].lower() for day in (first, last))
    if first == last:
        return f"el {first.day} de {first_month}"
    if first.month == last.month:
        return f"del {first.day} al {last.day} de {last_month}"
    return f"del {first.day} de {first_month} al {last.day} de {last_month}"
