"""List the stored transactions by account and month."""

import re
import sqlite3
from dataclasses import dataclass

PAGE_SIZE = 200


@dataclass(frozen=True)
class Filters:
    """What the user wants to see. None means everything."""

    account_id: int | None = None
    month: str | None = None

    @property
    def values(self) -> dict[str, object]:
        """The values for WHERE."""
        return {
            "account": self.account_id,
            "first": self.month and f"{self.month}-01",
            "last": self.month and f"{self.month}-31",
        }


@dataclass(frozen=True)
class Totals:
    count: int
    in_cents: int
    out_cents: int


WHERE = (
    "WHERE (:account IS NULL OR account_id = :account) "
    "AND (:first IS NULL OR booked_on BETWEEN :first AND :last) "
)


def read_filters(
    account: str | None, month: str | None, account_ids: set[int], months: list[str]
) -> Filters:
    """Ignore a value that no longer exists, so that old bookmarks still open."""
    account_id = int(account) if account and re.fullmatch(r"[0-9]{1,15}", account) else None
    return Filters(
        account_id if account_id in account_ids else None, month if month in months else None
    )


def list_months(connection: sqlite3.Connection) -> list[str]:
    """Return the months with transactions as "2031-02", the newest first."""
    rows = connection.execute(
        "SELECT DISTINCT substr(booked_on, 1, 7) FROM transactions ORDER BY 1 DESC"
    )
    return [row[0] for row in rows]


def add_up(connection: sqlite3.Connection, filters: Filters) -> Totals:
    row = connection.execute(
        "SELECT count(*), coalesce(sum(max(amount_cents, 0)), 0), "  # noqa: S608 (constants only)
        f"coalesce(sum(min(amount_cents, 0)), 0) FROM transactions {WHERE}",
        filters.values,
    ).fetchone()
    return Totals(*row)


def list_page(connection: sqlite3.Connection, filters: Filters, page: int) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT booked_on, amount_cents, raw_description, bank_name, accounts.name AS account "  # noqa: S608 (constants only)
        f"FROM transactions JOIN accounts ON accounts.id = account_id {WHERE}"
        "ORDER BY booked_on DESC, transactions.id LIMIT :limit OFFSET :offset",
        filters.values | {"limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE},
    ).fetchall()
