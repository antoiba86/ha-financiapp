"""Find the stored transactions by account, period, category and text."""

import csv
import io
import json
import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from .dates import format_date
from .importers.columns import normalise
from .money import AmountError, parse_amount
from .periods import LAST_MONTHS, MonthRule, split_months

PAGE_SIZE = 200
MAX_TEXT_LENGTH = 60
SPECIAL_CATEGORIES = {
    "none": "Sin categoría",
    "transfer": "No cuentan",
    "cash": "Efectivo sacado",
}


CSV_COLUMNS = (
    "Fecha", "Fecha valor", "Cuenta", "Comercio", "Tipo", "Categoría", "Importe", "Saldo",
    "Texto del banco", "Producto",
)  # fmt: skip
CSV_TYPES = {"normal": "Normal", "transfer": "Traspaso", "cash": "Efectivo"}


@dataclass(frozen=True)
class Filters:
    """What the user wants to see. None means everything. The category is an id or a special one."""

    account: str | None = None
    month: str | None = None
    category: str | None = None
    text: str | None = None
    first: str | None = None
    last: str | None = None
    # The ids of the recurring charges, when the user wants to see only these.
    recurring: frozenset[int] | None = None

    @property
    def values(self) -> dict[str, object]:
        """The values for WHERE."""
        return {
            "account": self.account,
            "first": self.first,
            "last": self.last,
            "category": self.category,
            "words": self.text and normalise(self.text),
            "cents": self.text and _read_cents(self.text),
            "ids": None if self.recurring is None else json.dumps(sorted(self.recurring)),
        }

    @property
    def arguments(self) -> dict[str, str]:
        """The values for a link."""
        chosen = {
            "q": self.text,
            "account": self.account,
            "month": self.month,
            "category": self.category,
            "recurring": None if self.recurring is None else "1",
        }
        return {name: value for name, value in chosen.items() if value is not None}


@dataclass(frozen=True)
class Totals:
    count: int
    income_cents: int
    spending_cents: int
    cash_cents: int
    transfer_cents: int
    transfer_count: int


# What the user wrote, or the products of the ticket. A discount is not a product.
PRODUCT = (
    "coalesce(product, (SELECT group_concat(ticket_items.name, ', ' ORDER BY ticket_items.id) "
    "FROM ticket_matches JOIN ticket_items USING (ticket_id) "
    "WHERE transaction_id = transactions.id AND coalesce(ticket_items.total_cents, 1) > 0))"
)
FROM = (
    "FROM transactions JOIN accounts ON accounts.id = account_id "  # noqa: S608 (constants only)
    "LEFT JOIN categories ON categories.id = category_id "
    "WHERE (:account IS NULL OR account_id = CAST(:account AS INTEGER)) "
    "AND (:first IS NULL OR booked_on BETWEEN :first AND :last) "
    "AND CASE :category WHEN 'none' THEN type = 'normal' AND category_id IS NULL "
    "WHEN 'transfer' THEN type = 'transfer' WHEN 'cash' THEN type = 'cash' "
    "ELSE :category IS NULL OR category_id = CAST(:category AS INTEGER) END "
    "AND (:ids IS NULL OR transactions.id IN (SELECT value FROM json_each(:ids))) "
    "AND (:words IS NULL OR abs(amount_cents) = :cents "
    f"OR instr(normalise(concat_ws(' ', merchant, raw_description, {PRODUCT})), :words)) "
)
# Money received in an expense category is a refund, so it makes the spending smaller. Without a
# category, only the sign can decide.
IS_INCOME = "type = 'normal' AND coalesce(kind = 'income', amount_cents > 0)"
# Withdrawn cash is spending, because the app does not see what the cash buys.
IS_SPENDING = "(type = 'cash' OR type = 'normal' AND coalesce(kind = 'expense', amount_cents < 0))"


def _read_cents(text: str) -> int | None:
    """Return the amount that the user searches, without its sign."""
    try:
        return abs(parse_amount(text))
    except AmountError:
        return None


def read_filters(
    arguments: Mapping[str, str],
    account_ids: set[int],
    months: list[str],
    category_ids: set[int],
    rule: MonthRule,
    today: date,
) -> Filters:
    """Ignore a value that no longer exists, so that old bookmarks still open."""

    def known(name: str, values: set[str]) -> str | None:
        value = arguments.get(name)
        return value if value in values else None

    period = known("month", {*months, *list_years(months), *LAST_MONTHS})
    if split_months(arguments.get("month", "")):
        period = arguments["month"]
    first, last = rule.dates(period, today) if period else (None, None)
    text = " ".join(arguments.get("q", "").split())[:MAX_TEXT_LENGTH]
    return Filters(
        known("account", set(map(str, account_ids))),
        period,
        known("category", set(map(str, category_ids)) | SPECIAL_CATEGORIES.keys()),
        text if normalise(text) else None,
        first,
        last,
    )


def list_months(connection: sqlite3.Connection, rule: MonthRule) -> list[str]:
    """Return the months with transactions as "2031-02", the newest first."""
    rows = connection.execute(
        f"SELECT DISTINCT {rule.sql} FROM transactions ORDER BY 1 DESC"  # noqa: S608 (constants only)
    )
    return [row[0] for row in rows]


def list_years(months: list[str]) -> list[str]:
    return sorted({month[:4] for month in months}, reverse=True)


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
        "SELECT transactions.id, booked_on, amount_cents, merchant, "
        f"{PRODUCT} AS product, type, categories.name AS category, accounts.name AS account {FROM}"
        "ORDER BY booked_on DESC, transactions.id LIMIT :limit OFFSET :offset",
        filters.values | {"limit": PAGE_SIZE, "offset": (page - 1) * PAGE_SIZE},
    ).fetchall()


def export_csv(connection: sqlite3.Connection, filters: Filters) -> str:
    """Return the transactions as a CSV that a Spanish spreadsheet opens."""
    output = io.StringIO()
    writer = csv.writer(output, delimiter=";")
    writer.writerow(CSV_COLUMNS)
    rows = connection.execute(
        "SELECT booked_on, value_on, accounts.name AS account, merchant, type, "
        f"categories.name AS category, amount_cents, balance_cents, raw_description, "
        f"{PRODUCT} AS product "
        f"{FROM} ORDER BY booked_on DESC, transactions.id",
        filters.values,
    )
    for row in rows:
        writer.writerow(
            [
                _csv_date(row["booked_on"]),
                _csv_date(row["value_on"]),
                _csv_text(row["account"]),
                _csv_text(row["merchant"]),
                CSV_TYPES[row["type"]],
                _csv_text(row["category"] or ""),
                _csv_amount(row["amount_cents"]),
                _csv_amount(row["balance_cents"]),
                _csv_text(row["raw_description"]),
                _csv_text(row["product"] or ""),
            ]
        )
    return output.getvalue()


def _csv_date(value: str | None) -> str:
    return "" if value is None else format_date(date.fromisoformat(value))


def _csv_amount(cents: int | None) -> str:
    if cents is None:
        return ""
    return f"{'-' if cents < 0 else ''}{abs(cents) // 100},{abs(cents) % 100:02}"


def _csv_text(value: str) -> str:
    """Stop a spreadsheet from running a text of the bank as a formula."""
    return f"'{value}" if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value


def find_transaction(connection: sqlite3.Connection, transaction_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT transactions.*, accounts.name AS account, categories.name AS category, "
        "rules.pattern, (SELECT count(*) FROM transactions AS others "
        "WHERE others.merchant = transactions.merchant) AS alike, "
        "(SELECT count(*) FROM transactions AS others "
        "WHERE others.bank_merchant = transactions.bank_merchant) AS same_bank_name, "
        "name_rules.pattern AS name_pattern "
        "FROM transactions JOIN accounts ON accounts.id = account_id "
        "LEFT JOIN categories ON categories.id = transactions.category_id "
        "LEFT JOIN rules ON rules.id = rule_id "
        "LEFT JOIN rules AS name_rules ON name_rules.id = name_rule_id WHERE transactions.id = ?",
        (transaction_id,),
    ).fetchone()
    return row
