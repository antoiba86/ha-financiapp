"""Figures for the home page. Spending is a positive amount here."""

import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from .periods import format_days, is_month, month_end, month_of, shift_month
from .transactions import FROM, IS_SPENDING, Filters, Totals, add_up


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
    """The spending against the same days of the month before."""

    difference_cents: int
    days: str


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
        "SELECT coalesce(category_id, 'none'), coalesce(categories.name, 'Sin categoría'), "
        f"-sum(amount_cents) {FROM} AND {IS_SPENDING} GROUP BY category_id ORDER BY 3 DESC, 2",
        filters.values,
    )
    return make_bars([(str(key), name, cents) for key, name, cents in rows])


def spending_by_month(connection: sqlite3.Connection, filters: Filters) -> list[Bar]:
    """Return a bar for each month with transactions, the newest first."""
    rows = connection.execute(
        "SELECT substr(booked_on, 1, 7), "
        f"-coalesce(sum(amount_cents) FILTER (WHERE {IS_SPENDING}), 0) {FROM} "
        "GROUP BY 1 ORDER BY 1 DESC",
        filters.values,
    )
    return make_bars([(month, month, cents) for month, cents in rows])


def compare(
    connection: sqlite3.Connection, period: str, totals: Totals, today: date
) -> Comparison | None:
    """Compare a month with the same days of the month before.

    In the current month, the days end at the last stored transaction. A file from last week would
    make the spending look too low otherwise. None means that there is nothing to compare with.
    """
    if not is_month(period):
        return None
    first = date.fromisoformat(f"{shift_month(period, -1)}-01")
    last = month_end(month_of(first))
    if period == month_of(today):
        latest = connection.execute("SELECT max(booked_on) FROM transactions").fetchone()[0]
        until = min(today, date.fromisoformat(latest))
        if month_of(until) != period:
            return None
        if until < month_end(period):
            last = min(last, first + timedelta(days=until.day - 1))
    before = add_up(connection, Filters(first=first.isoformat(), last=last.isoformat()))
    if not before.count:
        return None
    return Comparison(before.spending_cents - totals.spending_cents, format_days(first, last))
