"""The balance of an account at the end of each day.

The balance of the bank is used when the extract has one. For other accounts the user writes the
balance of one day, and the transactions give the rest. Until then, the first transaction is taken
as the start of the account, with a balance of zero before it.
"""

import sqlite3
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from itertools import accumulate

from .periods import MonthRule, shift_month

CHART_DAYS = 365
CHART_WIDTH = 600
CHART_HEIGHT = 160


@dataclass(frozen=True)
class Balance:
    """The days with a change, from the oldest to the newest."""

    days: list[tuple[date, int]]
    from_bank: bool
    from_zero: bool = False

    @property
    def cents(self) -> int:
        return self.days[-1][1]

    @property
    def on(self) -> date:
        return self.days[-1][0]


@dataclass(frozen=True)
class Chart:
    """A line for an SVG of CHART_WIDTH x CHART_HEIGHT, with one point for each day."""

    path: str
    points: list[tuple[date, int]]
    highest: int
    lowest: int


def _end_of_day(rows: list[sqlite3.Row]) -> int | None:
    """Return the balance after the last transaction of a day, in any order of the rows.

    The balance after each transaction is the one before the next. Only the last one is left over.
    """
    known = [row for row in rows if row["balance_cents"] is not None]
    left = Counter(row["balance_cents"] for row in known)
    left -= Counter(row["balance_cents"] - row["amount_cents"] for row in known)
    return next(iter(left)) if left.total() == 1 else None


def read_balance(connection: sqlite3.Connection, account_id: int) -> Balance | None:
    """Return None if no balance is known and the transactions cannot give one."""
    by_day: dict[str, list[sqlite3.Row]] = {}
    for row in connection.execute(
        "SELECT booked_on, amount_cents, balance_cents FROM transactions "
        "WHERE account_id = ? ORDER BY booked_on",
        (account_id,),
    ):
        by_day.setdefault(row["booked_on"], []).append(row)
    known = {day: end for day, rows in by_day.items() if (end := _end_of_day(rows)) is not None}
    from_bank = bool(known)
    from_zero = False
    if not from_bank:
        on, cents = connection.execute(
            "SELECT known_balance_on, known_balance_cents FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        from_zero = on is None
        if not from_zero:
            known[on] = cents
            by_day.setdefault(on, [])

    days = sorted(by_day)
    change = {day: sum(row["amount_cents"] for row in by_day[day]) for day in days}
    if from_zero:
        # Below zero, the account had money before the first transaction, so an extract is missing.
        if not days or min(accumulate(change.values())) < 0:
            return None
        known[days[0]] = change[days[0]]
    first_known = min(known)
    balances = dict(known)
    cents = known[first_known]
    for day in days[days.index(first_known) + 1 :]:
        cents = balances[day] = known.get(day, cents + change[day])
    cents = known[first_known]
    for index in range(days.index(first_known), 0, -1):
        cents -= change[days[index]]
        balances[days[index - 1]] = cents
    return Balance([(date.fromisoformat(day), balances[day]) for day in days], from_bank, from_zero)


def make_chart(balance: Balance, days: int = CHART_DAYS) -> Chart | None:
    """Draw the last days as steps. One day alone gives no line."""
    start = max(balance.days[0][0], balance.on - timedelta(days=days))
    if start == balance.on:
        return None
    points = []
    changes = dict(balance.days)
    cents = [value for day, value in balance.days if day <= start][-1]
    for number in range((balance.on - start).days + 1):
        day = start + timedelta(days=number)
        cents = changes.get(day, cents)
        points.append((day, cents))
    values = [value for _day, value in points]
    highest, lowest = max(values), min(values)

    def y(value: int) -> int:
        if highest == lowest:
            return CHART_HEIGHT // 2
        return (highest - value) * CHART_HEIGHT // (highest - lowest)

    path = f"M0 {y(values[0])}"
    for index, value in enumerate(values[1:], start=1):
        if value != values[index - 1] or index == len(values) - 1:
            path += f"H{index * CHART_WIDTH // (len(values) - 1)}V{y(value)}"
    return Chart(path, points, highest, lowest)


def month_ends(balance: Balance, rule: MonthRule, limit: int = 12) -> list[tuple[str, int]]:
    """Return the last balance of each month, the newest first."""
    month, oldest = rule.month_of(balance.on), rule.month_of(balance.days[0][0])
    ends: list[tuple[str, int]] = []
    while month >= oldest and len(ends) < limit:
        last = rule.last_day(month)
        ends.append((month, [cents for day, cents in balance.days if day <= last][-1]))
        month = shift_month(month, -1)
    return ends
