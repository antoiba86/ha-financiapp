"""Find the charges that repeat: subscriptions, bills and yearly payments.

This only describes the transactions. It never changes what counts as spending.
"""

import sqlite3
from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from .importers.columns import normalise
from .merchants import UNNAMED

# The months between two charges, and how many days a charge can come early or late.
PERIODS = {1: 6, 2: 8, 3: 10, 6: 15, 12: 25}
NEVER = 0
# Two charges in a year say little, so only a bill can repeat with two.
FEW = 2
ENOUGH = 3
YEAR = 12
HALF_YEAR = 6
# A charge that is not a bill repeats with almost the same amount.
MAX_CHANGE_PERCENT = 25
MAX_RISE_PERCENT = 100
BILL_CATEGORIES = {"housing", "utilities", "subscriptions", "insurance", "taxes"}
BILL_TEXTS = ("adeudo ", "recibo ", "cargo por amortizacion ")
UPCOMING_DAYS = 60
RECENT_DAYS = 45


@dataclass(frozen=True)
class Payment:
    """What a merchant charged on one day. The amount is positive."""

    day: date
    cents: int
    ids: tuple[int, ...]


@dataclass(frozen=True)
class Recurring:
    merchant: str
    months: int
    payments: tuple[Payment, ...]
    ended: bool

    @property
    def last(self) -> Payment:
        return self.payments[-1]

    @property
    def next_on(self) -> date:
        return add_months(self.last.day, self.months)

    @property
    def change(self) -> tuple[int, date] | None:
        """Return the price before the current one, and the day of the new price.

        The amount of a bill such as electricity changes each time, so that is not a new price.
        """
        index = len(self.payments) - 1
        while index >= 0 and self.payments[index].cents == self.last.cents:
            index -= 1
        if index < 0:
            return None
        before = self.payments[index].cents
        steady = index > 0 and self.payments[index - 1].cents == before
        if not steady and self.months < HALF_YEAR:
            return None
        return before, self.payments[index + 1].day

    @property
    def varies(self) -> bool:
        """The next amount is not known, so the page shows the average of a year."""
        cents = [payment.cents for payment in self.payments[-ENOUGH:]]
        return self.months < HALF_YEAR and self.change is None and len(set(cents)) > 1

    @property
    def cents(self) -> int:
        """The amount to expect in the next charge."""
        if not self.varies:
            return self.last.cents
        latest = self.payments[-(YEAR // self.months) :]
        return round_division(sum(payment.cents for payment in latest), len(latest))

    @property
    def yearly_cents(self) -> int:
        return self.cents * (YEAR // self.months)

    @property
    def ids(self) -> set[int]:
        return {item for payment in self.payments for item in payment.ids}


@dataclass(frozen=True)
class Upcoming:
    day: date
    late: bool
    charge: Recurring


def round_division(number: int, parts: int) -> int:
    """Divide positive cents without floats."""
    return (2 * number + parts) // (2 * parts)


def add_months(day: date, months: int) -> date:
    index = day.year * YEAR + day.month - 1 + months
    year, month = index // YEAR, index % YEAR + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def find_recurring(connection: sqlite3.Connection, today: date) -> list[Recurring]:
    """Return the charges that repeat, by name. A charge can have ended."""
    newest = {
        row["account_id"]: date.fromisoformat(row["day"])
        for row in connection.execute(
            "SELECT account_id, max(booked_on) AS day FROM transactions GROUP BY account_id"
        )
    }
    groups: defaultdict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in connection.execute(
        "SELECT transactions.id, account_id, merchant, booked_on, -amount_cents AS cents, "
        "normalise(raw_description) AS text, repeats, categories.key FROM transactions "
        "LEFT JOIN categories ON categories.id = category_id "
        "WHERE type = 'normal' AND amount_cents < 0 ORDER BY booked_on, transactions.id"
    ):
        if row["merchant"] not in UNNAMED:
            groups[row["merchant"]].append(row)
    found = []
    for merchant, rows in groups.items():
        for months, payments in _find_series(rows):
            series = Recurring(merchant, months, tuple(payments), ended=False)
            # Without a newer extract, nobody knows if the charge came.
            known = min(today, newest[rows[-1]["account_id"]])
            ended = known > series.next_on + timedelta(days=PERIODS[months])
            found.append(Recurring(merchant, months, tuple(payments), ended))
    return sorted(found, key=lambda item: (normalise(item.merchant), item.cents))


def _find_series(rows: Sequence[sqlite3.Row]) -> list[tuple[int, list[Payment]]]:
    """Return the series of one merchant. What the user chose wins over the dates."""
    payments = _by_day(rows)
    chosen = next((row["repeats"] for row in reversed(rows) if row["repeats"] is not None), None)
    if chosen == NEVER:
        return []
    if chosen is not None:
        return [(chosen, payments)]
    bill = any(row["key"] in BILL_CATEGORIES or row["text"].startswith(BILL_TEXTS) for row in rows)
    whole = _detect(payments, bill=bill)
    if whole:
        return [whole]
    # A shop can have a subscription between other purchases, always with the same amount.
    amounts: defaultdict[int, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        amounts[row["cents"]].append(row)
    series = (_detect(_by_day(same), bill=False) for same in amounts.values())
    return [item for item in series if item]


def _by_day(rows: Iterable[sqlite3.Row]) -> list[Payment]:
    """Add up the charges of a day, such as the two lines of a phone company."""
    days: defaultdict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        days[row["booked_on"]].append(row)
    return [
        Payment(
            date.fromisoformat(day),
            sum(row["cents"] for row in same),
            tuple(row["id"] for row in same),
        )
        for day, same in days.items()
    ]


def _detect(payments: list[Payment], *, bill: bool) -> tuple[int, list[Payment]] | None:
    for months in PERIODS:
        latest = _latest_run(payments, months, bill=bill)
        if len(latest) >= (FEW if bill and months >= HALF_YEAR else ENOUGH):
            return months, latest
    return None


def _latest_run(payments: list[Payment], months: int, *, bill: bool) -> list[Payment]:
    """Return the newest payments that follow each other with this period."""
    start = len(payments) - 1
    while start > 0:
        before, after = payments[start - 1], payments[start]
        # A steady price that jumps is a new price of the same charge.
        steady = start > 1 and payments[start - 2].cents == before.cents
        percent = MAX_RISE_PERCENT if steady else MAX_CHANGE_PERCENT
        late = abs((after.day - add_months(before.day, months)).days)
        change = abs(after.cents - before.cents) * 100
        if late > PERIODS[months] or not (bill or change <= percent * before.cents):
            break
        start -= 1
    return payments[start:]


def list_upcoming(charges: Iterable[Recurring], today: date) -> list[Upcoming]:
    """Return the expected charges of the next days, and the ones that did not arrive yet."""
    limit = today + timedelta(days=UPCOMING_DAYS)
    found = []
    for charge in charges:
        if charge.ended:
            continue
        count = 1
        while (day := add_months(charge.last.day, charge.months * count)) <= limit:
            # Only the first one can be late: the others follow it.
            if day >= today or count == 1:
                found.append(Upcoming(day, day < today, charge))
            count += 1
    return sorted(found, key=lambda item: (item.day, normalise(item.charge.merchant)))


def list_rises(charges: Iterable[Recurring], today: date) -> list[Recurring]:
    """Return the charges with a higher price in the last weeks."""
    return [
        charge
        for charge in charges
        if not charge.ended
        and charge.change
        and charge.change[0] < charge.last.cents
        and (today - charge.change[1]).days <= RECENT_DAYS
    ]


def recurring_ids(charges: Iterable[Recurring]) -> set[int]:
    return set().union(*(charge.ids for charge in charges))


def save_repeats(connection: sqlite3.Connection, merchant: str, months: int | None) -> None:
    """Keep the choice of the user for a merchant. None lets the app look at the dates."""
    connection.execute("UPDATE transactions SET repeats = ? WHERE merchant = ?", (months, merchant))
