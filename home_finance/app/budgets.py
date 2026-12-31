"""Monthly budgets of the expense categories. Spending is a positive amount here."""

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass

from .db import transaction
from .periods import MonthRule
from .reports import spending_by_category
from .transactions import Filters, list_months

AVERAGE_MONTHS = 3


@dataclass(frozen=True)
class Budget:
    key: str
    name: str
    cents: int
    spent_cents: int

    @property
    def left_cents(self) -> int:
        return self.cents - self.spent_cents

    @property
    def used(self) -> int:
        """The percentage of the budget that is spent. It can be more than 100."""
        return max(0, self.spent_cents) * 100 // self.cents


@dataclass(frozen=True)
class Averages:
    """The spending of a normal month in each category, by its id."""

    first_month: str
    last_month: str
    cents: dict[str, int]


def list_budgets(connection: sqlite3.Connection, spent: Mapping[str, int]) -> list[Budget]:
    """Return the budgets, the most used first. `spent` has the spending by category id."""
    rows = connection.execute(
        "SELECT id, name, monthly_budget_cents FROM categories "
        "WHERE kind = 'expense' AND monthly_budget_cents IS NOT NULL ORDER BY name COLLATE NOCASE"
    )
    budgets = [Budget(str(key), name, cents, spent.get(str(key), 0)) for key, name, cents in rows]
    return sorted(budgets, key=lambda budget: -budget.used)


def add_budgets(budgets: list[Budget]) -> Budget | None:
    """Return the total, or None when one budget or none makes it useless."""
    if len(budgets) < 2:
        return None
    return Budget("", "Total", sum(b.cents for b in budgets), sum(b.spent_cents for b in budgets))


def average_spending(
    connection: sqlite3.Connection, rule: MonthRule, this_month: str
) -> Averages | None:
    """Use the last complete months with transactions. None means that there are none."""
    complete = [month for month in list_months(connection, rule) if month < this_month]
    months = complete[:AVERAGE_MONTHS]
    if not months:
        return None
    filters = Filters(
        first=rule.first_day(months[-1]).isoformat(), last=rule.last_day(months[0]).isoformat()
    )
    bars = spending_by_category(connection, filters)
    averages = {bar.key: bar.cents // len(months) for bar in bars}
    return Averages(
        months[-1], months[0], {key: cents for key, cents in averages.items() if cents > 0}
    )


def save_budgets(connection: sqlite3.Connection, budgets: Mapping[int, int | None]) -> None:
    """Save the budget of each category id. None removes it."""
    with transaction(connection):
        connection.executemany(
            "UPDATE categories SET monthly_budget_cents = ? WHERE id = ?",
            [(cents, key) for key, cents in budgets.items()],
        )
