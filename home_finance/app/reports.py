"""Figures for the home page. Spending is a positive amount here."""

import sqlite3
from dataclasses import dataclass
from datetime import date

from .dates import format_month
from .periods import MonthRule, format_days, is_month, shift_month
from .transactions import FROM, IS_INCOME, IS_SPENDING, SPECIAL_CATEGORIES, Filters, Totals, add_up

SPARK_WIDTH = 100
SPARK_HEIGHT = 34
SPARK_MARGIN = 2
TREND_MONTHS = 6


@dataclass(frozen=True)
class Bar:
    """One row of a bar chart. The width and the share are percentages."""

    key: str
    name: str
    cents: int
    width: int
    share: int


@dataclass(frozen=True)
class Comparison:
    """How much more there is than in the same days of the month before."""

    spending_cents: int
    income_cents: int
    days: str

    @property
    def saved_cents(self) -> int:
        return self.income_cents - self.spending_cents


@dataclass(frozen=True)
class Trend:
    """The complete months of a small line chart, from the oldest to the newest."""

    first_month: str
    last_month: str
    spending: list[int]
    income: list[int]

    @property
    def months(self) -> str:
        """Name the months, such as "De julio a noviembre". The years appear when they differ."""
        names = [format_month(month).lower() for month in (self.first_month, self.last_month)]
        if self.first_month[:4] == self.last_month[:4]:
            names = [name.split()[0] for name in names]
        return f"De {names[0]} a {names[1]}"

    @property
    def saved(self) -> list[int]:
        return [income - spent for income, spent in zip(self.income, self.spending, strict=True)]


def make_bars(rows: list[tuple[str, str, int]]) -> list[Bar]:
    """Scale the bars to the largest one. More refunds than spending gives no bar."""
    largest = max((cents for _key, _name, cents in rows), default=0)
    total = sum(cents for _key, _name, cents in rows)

    def percent(cents: int, whole: int) -> int:
        return round(max(0, cents) * 100 / whole) if whole > 0 else 0

    return [
        Bar(key, name, cents, percent(cents, largest), percent(cents, total))
        for key, name, cents in rows
    ]


def spending_by_category(connection: sqlite3.Connection, filters: Filters) -> list[Bar]:
    rows = connection.execute(
        "SELECT CASE type WHEN 'cash' THEN 'cash' ELSE coalesce(category_id, 'none') END, "
        f"categories.name, -sum(amount_cents) {FROM} AND {IS_SPENDING} "
        "GROUP BY 1 ORDER BY 3 DESC, 2",
        filters.values,
    )
    return make_bars(
        [(str(key), name or SPECIAL_CATEGORIES[key], cents) for key, name, cents in rows]
    )


def spending_by_month(
    connection: sqlite3.Connection, filters: Filters, rule: MonthRule
) -> list[Bar]:
    """Return a bar for each month with transactions, the newest first."""
    rows = connection.execute(
        f"SELECT {rule.sql}, "
        f"-coalesce(sum(amount_cents) FILTER (WHERE {IS_SPENDING}), 0) {FROM} "
        "GROUP BY 1 ORDER BY 1 DESC",
        filters.values,
    )
    return make_bars([(month, month, cents) for month, cents in rows])


def compare(
    connection: sqlite3.Connection, period: str, totals: Totals, rule: MonthRule, today: date
) -> Comparison | None:
    """Compare a month with the same days of the month before.

    In the current month, the days end at the last stored transaction. A file from last week would
    make the spending look too low otherwise. None means that there is nothing to compare with.
    """
    if not is_month(period):
        return None
    before = shift_month(period, -1)
    first, last = rule.first_day(before), rule.last_day(before)
    days = f"en {format_month(before).split()[0].lower()}"
    if period == rule.month_of(today):
        latest = connection.execute("SELECT max(booked_on) FROM transactions").fetchone()[0]
        until = min(today, date.fromisoformat(latest))
        if rule.month_of(until) != period:
            return None
        same_day = first + (until - rule.first_day(period))
        if until < rule.last_day(period) and same_day < last:
            last = same_day
            days = format_days(first, last)
    earlier = add_up(connection, Filters(first=first.isoformat(), last=last.isoformat()))
    if not earlier.count:
        return None
    return Comparison(
        earlier.spending_cents - totals.spending_cents,
        totals.income_cents - earlier.income_cents,
        days,
    )


def spark_path(values: list[int]) -> str:
    """Draw the values from left to right in a box of SPARK_WIDTH x SPARK_HEIGHT."""
    lowest, highest = min(values), max(values)
    room = SPARK_HEIGHT - 2 * SPARK_MARGIN
    points = []
    for index, value in enumerate(values):
        x = index * SPARK_WIDTH // (len(values) - 1)
        # Equal values give a line in the middle.
        up = (value - lowest) * room // (highest - lowest) if highest > lowest else room // 2
        points.append(f"{x} {SPARK_HEIGHT - SPARK_MARGIN - up}")
    return "M" + "L".join(points)


def spending_and_income(
    connection: sqlite3.Connection, first: str, last: str, rule: MonthRule, this_month: str
) -> Trend | None:
    """Return the months from `first` to `last`. One month is not a line, so it gives None.

    The current month is not complete, and a line that falls at its end would be wrong. A month
    before the first transaction does not count. A later one without transactions is zero.
    """
    last = min(last, shift_month(this_month, -1))
    dates = Filters(first=rule.first_day(first).isoformat(), last=rule.last_day(last).isoformat())
    rows = connection.execute(
        f"SELECT {rule.sql}, -coalesce(sum(amount_cents) FILTER (WHERE {IS_SPENDING}), 0), "
        f"coalesce(sum(amount_cents) FILTER (WHERE {IS_INCOME}), 0) {FROM} GROUP BY 1 ORDER BY 1",
        dates.values,
    )
    known = {month: (spent, income) for month, spent, income in rows}
    if not known or min(known) == last:
        return None
    months = [min(known)]
    while months[-1] < last:
        months.append(shift_month(months[-1], 1))
    spending, income = zip(*(known.get(month, (0, 0)) for month in months), strict=True)
    return Trend(months[0], last, list(spending), list(income))
