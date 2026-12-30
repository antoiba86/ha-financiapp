"""List the stored transactions by account, month and category."""

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass

PAGE_SIZE = 200
SPECIAL_CATEGORIES = {
    "none": "Sin categoría",
    "transfer": "Traspasos",
    "cash": "Efectivo sacado",
}


@dataclass(frozen=True)
class Filters:
    """What the user wants to see. None means everything. The category is an id or a special one."""

    account: str | None = None
    month: str | None = None
    category: str | None = None

    @property
    def values(self) -> dict[str, object]:
        """The values for WHERE."""
        return {
            "account": self.account,
            "first": self.month and f"{self.month}-01",
            "last": self.month and f"{self.month}-31",
            "category": self.category,
        }

    @property
    def arguments(self) -> dict[str, str]:
        """The values for a link."""
        chosen = {"account": self.account, "month": self.month, "category": self.category}
        return {name: value for name, value in chosen.items() if value is not None}


@dataclass(frozen=True)
class Totals:
    count: int
    income_cents: int
    spending_cents: int
    cash_cents: int
    transfer_cents: int
    transfer_count: int


FROM = (
    "FROM transactions JOIN accounts ON accounts.id = account_id "
    "LEFT JOIN categories ON categories.id = category_id "
    "WHERE (:account IS NULL OR account_id = CAST(:account AS INTEGER)) "
    "AND (:first IS NULL OR booked_on BETWEEN :first AND :last) "
    "AND CASE :category WHEN 'none' THEN type = 'normal' AND category_id IS NULL "
    "WHEN 'transfer' THEN type = 'transfer' WHEN 'cash' THEN type = 'cash' "
    "ELSE :category IS NULL OR category_id = CAST(:category AS INTEGER) END "
)
# Money received in an expense category is a refund, so it makes the spending smaller. Without a
# category, only the sign can decide.
IS_INCOME = "type = 'normal' AND coalesce(kind = 'income', amount_cents > 0)"
IS_SPENDING = "type = 'normal' AND coalesce(kind = 'expense', amount_cents < 0)"


def read_filters(
    arguments: Mapping[str, str], account_ids: set[int], months: list[str], category_ids: set[int]
) -> Filters:
    """Ignore a value that no longer exists, so that old bookmarks still open."""

    def known(name: str, values: set[str]) -> str | None:
        value = arguments.get(name)
        return value if value in values else None

    return Filters(
        known("account", set(map(str, account_ids))),
        known("month", set(months)),
        known("category", set(map(str, category_ids)) | SPECIAL_CATEGORIES.keys()),
    )


def list_months(connection: sqlite3.Connection) -> list[str]:
    """Return the months with transactions as "2031-02", the newest first."""
    rows = connection.execute(
        "SELECT DISTINCT substr(booked_on, 1, 7) FROM transactions ORDER BY 1 DESC"
    )
    return [row[0] for row in rows]


def add_up(connection: sqlite3.Connection, filters: Filters) -> Totals:
    row = connection.execute(
        "SELECT count(*), "
        f"coalesce(sum(amount_cents) FILTER (WHERE {IS_INCOME}), 0), "
        f"coalesce(sum(amount_cents) FILTER (WHERE {IS_SPENDING}), 0), "
        "coalesce(sum(amount_cents) FILTER (WHERE type = 'cash'), 0), "
        "coalesce(sum(amount_cents) FILTER (WHERE type = 'transfer'), 0), "
        f"count(*) FILTER (WHERE type = 'transfer') {FROM}",
        filters.values,
    ).fetchone()
    return Totals(*row)


def list_page(connection: sqlite3.Connection, filters: Filters, page: int) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT transactions.id, booked_on, amount_cents, merchant, type, "
        f"categories.name AS category, accounts.name AS account {FROM}"
        "ORDER BY booked_on DESC, transactions.id LIMIT :limit OFFSET :offset",
        filters.values | {"limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE},
    ).fetchall()


def find_transaction(connection: sqlite3.Connection, transaction_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT transactions.*, accounts.name AS account, categories.name AS category, "
        "rules.pattern, (SELECT count(*) FROM transactions AS others "
        "WHERE others.merchant = transactions.merchant) AS alike "
        "FROM transactions JOIN accounts ON accounts.id = account_id "
        "LEFT JOIN categories ON categories.id = transactions.category_id "
        "LEFT JOIN rules ON rules.id = rule_id WHERE transactions.id = ?",
        (transaction_id,),
    ).fetchone()
    return row
