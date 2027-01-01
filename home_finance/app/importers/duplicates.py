"""Find the rows of an extract that are already stored."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from .columns import normalise
from .extract import ExtractRow


@dataclass(frozen=True)
class Stored:
    """A stored transaction of the same account."""

    id: int
    booked_on: date
    amount_cents: int
    raw_description: str
    balance_cents: int | None = None
    bank_id: str | None = None


def _all(text: str) -> str:
    return text


def _concept(text: str) -> str:
    return normalise(text.split(" | ")[0])


def _nothing(_text: str) -> str:
    return ""


# If the balance must be equal, and the part of the text that must be equal.
PASSES: tuple[tuple[bool, Callable[[str], str]], ...] = (
    (True, _all),
    (True, _concept),
    (True, _nothing),
    (False, _all),
)


def find_duplicates(rows: Sequence[ExtractRow], stored: Iterable[Stored]) -> dict[int, int | None]:
    """Map the line of each duplicate to its stored transaction.

    A bank id decides when both sides have one. Otherwise each stored transaction explains only
    one row, so two equal purchases stay two. None means that the file repeats a bank id.

    A bank can write another text for the same transaction in each kind of extract. So the text
    decides only without a balance. With one, it chooses between the transactions that fit.
    """
    duplicates: dict[int, int | None] = {}
    by_id: dict[str, Stored] = {}
    alike: defaultdict[tuple[date, int], list[Stored]] = defaultdict(list)
    for item in stored:
        alike[item.booked_on, item.amount_cents].append(item)
        if item.bank_id is not None:
            by_id[item.bank_id] = item

    pending: list[ExtractRow] = []
    seen: set[str] = set()
    for row in rows:
        if row.bank_id is not None and row.bank_id in by_id:
            duplicates[row.line] = by_id[row.bank_id].id
        elif row.bank_id is not None and row.bank_id in seen:
            duplicates[row.line] = None
        else:
            pending.append(row)
            if row.bank_id is not None:
                seen.add(row.bank_id)

    # The surest pairs go first, so that a less sure row cannot take their place.
    for exact, same_part in PASSES:
        remaining = []
        for row in pending:
            candidates = alike[row.booked_on, row.moved_cents]
            part = same_part(row.raw_description)
            match = next(
                (
                    item
                    for item in candidates
                    if _is_same(row, item, exact) and same_part(item.raw_description) == part
                ),
                None,
            )
            if match is None:
                remaining.append(row)
            else:
                candidates.remove(match)
                duplicates[row.line] = match.id
        pending = remaining
    return duplicates


def _is_same(row: ExtractRow, item: Stored, exact: bool) -> bool:
    if row.bank_id is not None and item.bank_id is not None:
        return False
    if row.balance_cents is None or item.balance_cents is None:
        return not exact
    return exact and row.balance_cents == item.balance_cents
