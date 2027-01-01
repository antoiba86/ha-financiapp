from collections import Counter
from datetime import date, timedelta

from hypothesis import given
from hypothesis import strategies as st

from app.importers.duplicates import Stored, find_duplicates
from app.importers.extract import ExtractRow

DAY = date(2031, 2, 4)


def row(line, amount=-250, text="Cafe", balance=None, bank_id=None, day=DAY, tax=0):
    return ExtractRow(line, day, None, amount, balance, text, bank_id=bank_id, tax_cents=tax)


def stored(id, amount=-250, text="Cafe", balance=None, bank_id=None, day=DAY):
    return Stored(id, day, amount, text, balance, bank_id)


def test_only_the_difference_is_new_without_a_balance():
    rows = [row(1), row(2), row(3)]
    assert find_duplicates(rows, []) == {}
    assert find_duplicates(rows, [stored(7), stored(8)]) == {1: 7, 2: 8}
    assert find_duplicates(rows[:1], [stored(7), stored(8)]) == {1: 7}


def test_the_balance_tells_equal_purchases_apart():
    rows = [row(1, balance=1000), row(2, balance=750)]
    assert find_duplicates(rows, [stored(7, balance=750)]) == {2: 7}


def test_equal_rows_with_equal_balances_are_counted():
    rows = [row(1, balance=750), row(2, balance=750)]
    assert find_duplicates(rows, []) == {}
    assert find_duplicates(rows, [stored(7, balance=750)]) == {1: 7}


def test_a_missing_balance_matches_but_an_equal_balance_goes_first():
    items = [stored(7), stored(8, balance=750)]
    rows = [row(1, balance=1000), row(2, balance=750)]
    assert find_duplicates(rows, items) == {1: 7, 2: 8}
    assert find_duplicates([row(1)], [stored(8, balance=750)]) == {1: 8}


def test_an_equal_balance_needs_no_equal_text():
    assert find_duplicates([row(1, balance=750)], [stored(7, text="Bar", balance=750)]) == {1: 7}
    # Each stored transaction still explains only one row.
    rows = [row(1, balance=750), row(2, text="Te", balance=750)]
    assert find_duplicates(rows, [stored(7, text="Bar", balance=750)]) == {1: 7}
    # Without the balance on both sides, or with another day, amount or balance, it is new.
    for other in (
        row(1), row(1, balance=751), row(1, amount=-251, balance=750),
        row(1, balance=750, day=DAY + timedelta(1)),
    ):  # fmt: skip
        assert find_duplicates([other], [stored(7, text="Bar", balance=750)]) == {}
    assert find_duplicates([row(1, balance=750)], [stored(7, text="Bar")]) == {}


def test_the_text_chooses_between_equal_balances():
    items = [
        stored(7, text="Bar | uno | nota", balance=750),
        stored(8, text="Café | dos | nota", balance=750),
        stored(9, text="Cafe | tres", balance=750),
    ]
    rows = [
        row(1, text="Otro", balance=750),
        row(2, text="CAFE | dos", balance=750),
        row(3, text="Cafe | tres", balance=750),
    ]
    assert find_duplicates(rows, items) == {1: 7, 2: 8, 3: 9}
    assert find_duplicates(rows[1:2], items) == {2: 8}


def test_any_difference_makes_a_new_row():
    item = stored(7)
    for other in (row(1, amount=-251), row(1, text="Te"), row(1, day=DAY + timedelta(1))):
        assert find_duplicates([other], [item]) == {}


def test_the_bank_id_decides():
    rows = [row(1, bank_id="a"), row(2, bank_id="b"), row(3, bank_id="b")]
    # Equal in everything but the id, so it is a different transaction.
    assert find_duplicates(rows[:1], [stored(7, bank_id="z")]) == {}
    # The same id with another text is the same transaction. The file repeats "b".
    assert find_duplicates(rows, [stored(7, text="Otro", bank_id="a")]) == {1: 7, 3: None}
    assert find_duplicates(rows[:1], [stored(7)]) == {1: 7}


def test_the_tax_is_part_of_the_amount():
    assert find_duplicates([row(1, amount=525, tax=-100)], [stored(7, amount=425)]) == {1: 7}


@given(
    st.lists(
        st.tuples(st.integers(0, 3), st.sampled_from([-250, 250, -100]), st.sampled_from("AB")),
        max_size=25,
    ),
    st.data(),
)
def test_overlapping_extracts_give_every_transaction_once(movements, data):
    """Import two overlapping parts of an account in any order. Each has whole days."""
    ledger, balance = [], 0
    for line, (day, amount, text) in enumerate(sorted(movements, key=lambda item: item[0])):
        balance += amount
        ledger.append(row(line, amount, text, balance, day=DAY + timedelta(day)))
    last = DAY + timedelta(data.draw(st.integers(0, 3)))
    first = DAY + timedelta(data.draw(st.integers(0, (last - DAY).days)))
    parts = [
        [item for item in ledger if item.booked_on <= last],
        [item for item in ledger if item.booked_on >= first],
    ]
    if data.draw(st.booleans()):
        parts.reverse()
    with_balance = data.draw(st.booleans())
    saved = []
    for part in parts:
        rows = [
            row(r.line, r.amount_cents, r.raw_description, r.balance_cents, day=r.booked_on)
            if with_balance
            else row(r.line, r.amount_cents, r.raw_description, day=r.booked_on)
            for r in part
        ]
        found = find_duplicates(rows, saved)
        saved += [
            stored(
                len(saved) + n,
                r.amount_cents,
                r.raw_description,
                r.balance_cents,
                None,
                r.booked_on,
            )
            for n, r in enumerate(r for r in rows if r.line not in found)
        ]

    def key(item):
        return item.booked_on, item.amount_cents, item.raw_description

    assert Counter(map(key, saved)) == Counter(map(key, ledger))
