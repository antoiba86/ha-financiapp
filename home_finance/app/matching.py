"""Link each ticket to its bank charge. A link adds detail and never changes a total."""

import sqlite3
from collections import Counter
from dataclasses import dataclass

from .db import transaction
from .importers.columns import normalise
from .merchants import SMALL_WORDS, UNNAMED

# Days from the ticket to its charge. A link by the app needs the short window.
DAYS_BEFORE = 1
DAYS_AFTER = 5
MAX_DAYS_AFTER = 15
# The charges that the user can choose by hand.
NEARBY_BEFORE = 7
NEARBY_AFTER = 45
MAX_NEARBY = 30
# These words are in the names of many shops.
COMMON_WORDS = SMALL_WORDS | {
    "supermercado", "supermercados", "super", "restaurante", "bar", "cafe", "cafeteria",
    "farmacia", "tienda", "panaderia", "hotel", "gasolinera", "estacion", "servicio", "centro",
    "comercial", "compra", "pago", "tarjeta", "sl", "slu", "sa", "sau", "es", "com", "www",
    "espana", "spain",
}  # fmt: skip

# What the bank takes for a ticket. NULL when there is no charge.
EXPECTED = (
    "CASE WHEN tickets.payment_method IS 'cash' THEN NULL "
    "ELSE nullif(coalesce(tickets.card_cents, tickets.total_cents), 0) END"
)
IS_FREE = (
    "transactions.type <> 'cash' AND NOT EXISTS "
    "(SELECT 1 FROM ticket_matches WHERE transaction_id = transactions.id)"
)
DAYS = "CAST(julianday(booked_on) - julianday(purchased_on) AS INTEGER)"


@dataclass(frozen=True)
class Candidate:
    ticket_id: int
    transaction_id: int
    booked_on: str
    merchant: str
    account: str
    amount_cents: int
    # From the day of the ticket to the day of the charge.
    days: int
    same_shop: bool


@dataclass(frozen=True)
class State:
    """name: linked, cash, none, ask, late or waiting. The amount is what the bank takes."""

    name: str
    cents: int = 0


def looks_alike(shop: str, merchant: str) -> bool:
    """Compare the names without the words that many shops have."""
    first, second = _own_words(shop), _own_words(merchant)
    if not first or not second:
        return False
    short, long = sorted(("".join(first), "".join(second)), key=len)
    if len(short) > 4 and short in long:
        return True
    shared = set(first) & set(second)
    return len(shared) == min(len(set(first)), len(set(second))) or any(
        len(word) > 3 for word in shared
    )


def _own_words(name: str) -> list[str]:
    return [
        word for word in normalise(name).split() if word not in COMMON_WORDS and not word.isdigit()
    ]


def find_candidates(
    connection: sqlite3.Connection, ticket_id: int | None = None
) -> list[Candidate]:
    """Return the free charges with the amount of a ticket that has none, the best first."""
    # A bank name can be very different from the name on the ticket, so the links teach both.
    known = {
        (normalise(row["shop"]), row["bank_merchant"])
        for row in connection.execute(
            "SELECT tickets.merchant AS shop, bank_merchant FROM ticket_matches "
            "JOIN tickets ON tickets.id = ticket_id "
            "JOIN transactions ON transactions.id = transaction_id"
        )
        if row["bank_merchant"] not in UNNAMED
    }
    rows = connection.execute(
        "SELECT tickets.id AS ticket_id, tickets.merchant AS shop, transactions.id, booked_on, "  # noqa: S608 (constants only)
        "coalesce(transactions.merchant, '') AS merchant, bank_merchant, amount_cents, "
        f"accounts.name AS account, {DAYS} AS days FROM tickets "
        f"JOIN transactions ON amount_cents = -({EXPECTED}) "
        "AND booked_on BETWEEN date(purchased_on, :first) AND date(purchased_on, :last) "
        "JOIN accounts ON accounts.id = account_id "
        "WHERE status = 'confirmed' AND no_charge = 0 AND (:id IS NULL OR tickets.id = :id) "
        "AND NOT EXISTS (SELECT 1 FROM ticket_matches WHERE ticket_id = tickets.id) "
        "AND NOT EXISTS (SELECT 1 FROM refused_matches "
        f"WHERE ticket_id = tickets.id AND transaction_id = transactions.id) AND {IS_FREE}",
        {"id": ticket_id, "first": f"-{DAYS_BEFORE} days", "last": f"+{MAX_DAYS_AFTER} days"},
    )
    candidates = [
        Candidate(
            row["ticket_id"],
            row["id"],
            row["booked_on"],
            row["merchant"],
            row["account"],
            row["amount_cents"],
            row["days"],
            (normalise(row["shop"]), row["bank_merchant"]) in known
            or looks_alike(row["shop"], row["merchant"])
            or looks_alike(row["shop"], row["bank_merchant"] or ""),
        )
        for row in rows
    ]
    return sorted(
        candidates, key=lambda found: (not found.same_shop, abs(found.days), found.transaction_id)
    )


def link_clear(connection: sqlite3.Connection) -> None:
    """Link each ticket that fits one charge only, when the charge fits no other ticket.

    Call it in a transaction, after a change in the tickets or in the transactions.
    """
    # The user can correct a ticket after its link.
    connection.execute(
        "DELETE FROM ticket_matches WHERE confirmed_by = 'auto' AND NOT EXISTS "  # noqa: S608 (constants only)
        "(SELECT 1 FROM tickets JOIN transactions ON transactions.id = transaction_id "
        f"WHERE tickets.id = ticket_id AND amount_cents = -({EXPECTED}) "
        "AND booked_on BETWEEN date(purchased_on, ?) AND date(purchased_on, ?))",
        (f"-{DAYS_BEFORE} days", f"+{DAYS_AFTER} days"),
    )
    good = [
        found
        for found in find_candidates(connection)
        if found.same_shop and found.days <= DAYS_AFTER
    ]
    by_ticket = Counter(found.ticket_id for found in good)
    by_charge = Counter(found.transaction_id for found in good)
    connection.executemany(
        "INSERT INTO ticket_matches VALUES (?, ?, 'auto')",
        [
            (found.ticket_id, found.transaction_id)
            for found in good
            if by_ticket[found.ticket_id] == 1 and by_charge[found.transaction_id] == 1
        ],
    )


def read_states(connection: sqlite3.Connection) -> dict[int, State]:
    """Say what happens with the charge of each saved ticket."""
    asked = {found.ticket_id for found in find_candidates(connection)}
    states = {}
    for row in connection.execute(
        f"SELECT id, payment_method, no_charge, {EXPECTED} AS cents, "  # noqa: S608 (constants only)
        "EXISTS (SELECT 1 FROM ticket_matches WHERE ticket_id = tickets.id) AS linked, "
        # A newer charge shows that the bank had time to send this one.
        "coalesce(date(purchased_on, ?) < (SELECT max(booked_on) FROM transactions), 0) AS late "
        "FROM tickets WHERE status = 'confirmed'",
        (f"+{MAX_DAYS_AFTER} days",),
    ):
        if row["linked"]:
            name = "linked"
        elif row["payment_method"] == "cash":
            name = "cash"
        elif row["cents"] is None or row["no_charge"]:
            name = "none"
        elif row["id"] in asked:
            name = "ask"
        else:
            name = "late" if row["late"] else "waiting"
        states[row["id"]] = State(name, row["cents"] or 0)
    return states


def find_charge(connection: sqlite3.Connection, ticket_id: int) -> sqlite3.Row | None:
    """Return the transaction of a ticket."""
    row: sqlite3.Row | None = connection.execute(
        "SELECT transactions.*, accounts.name AS account, confirmed_by FROM ticket_matches "
        "JOIN transactions ON transactions.id = transaction_id "
        "JOIN accounts ON accounts.id = account_id WHERE ticket_id = ?",
        (ticket_id,),
    ).fetchone()
    return row


def find_ticket_id(connection: sqlite3.Connection, transaction_id: int) -> int | None:
    """Return the ticket of a transaction."""
    row = connection.execute(
        "SELECT ticket_id FROM ticket_matches WHERE transaction_id = ?", (transaction_id,)
    ).fetchone()
    return None if row is None else int(row[0])


def list_nearby(connection: sqlite3.Connection, ticket_id: int) -> list[sqlite3.Row]:
    """Return the free charges near the day of a ticket, the most similar amount first."""
    return connection.execute(
        "SELECT transactions.id, booked_on, transactions.merchant, amount_cents "  # noqa: S608 (constants only)
        "FROM tickets JOIN transactions "
        "ON booked_on BETWEEN date(purchased_on, :first) AND date(purchased_on, :last) "
        f"AND sign(amount_cents) = -sign({EXPECTED}) "
        f"WHERE tickets.id = :id AND {IS_FREE} "
        f"ORDER BY abs(amount_cents + {EXPECTED}), abs({DAYS}), transactions.id LIMIT :limit",
        {
            "id": ticket_id,
            "first": f"-{NEARBY_BEFORE} days",
            "last": f"+{NEARBY_AFTER} days",
            "limit": MAX_NEARBY,
        },
    ).fetchall()


def link(connection: sqlite3.Connection, ticket_id: int, transaction_id: int) -> bool:
    """Link the charge that the user chose. Return False if it is not free any more."""
    with transaction(connection):
        if transaction_id not in {row["id"] for row in list_nearby(connection, ticket_id)}:
            return False
        added = connection.execute(
            "INSERT OR IGNORE INTO ticket_matches VALUES (?, ?, 'user')",
            (ticket_id, transaction_id),
        )
        if not added.rowcount:
            return False
        connection.execute("UPDATE tickets SET no_charge = 0 WHERE id = ?", (ticket_id,))
        # Now the app knows one more name of a shop.
        link_clear(connection)
    return True


def refuse(connection: sqlite3.Connection, ticket_id: int) -> None:
    """Forget the charge of a ticket and the ones that the app suggests, and look for others."""
    with transaction(connection):
        refused = [found.transaction_id for found in find_candidates(connection, ticket_id)]
        refused += [
            row[0]
            for row in connection.execute(
                "DELETE FROM ticket_matches WHERE ticket_id = ? RETURNING transaction_id",
                (ticket_id,),
            ).fetchall()
        ]
        connection.executemany(
            "INSERT OR IGNORE INTO refused_matches VALUES (?, ?)",
            [(ticket_id, transaction_id) for transaction_id in refused],
        )
        link_clear(connection)


def expect_charge(connection: sqlite3.Connection, ticket_id: int, expected: bool) -> None:
    """Save if the user expects a charge for a ticket."""
    with transaction(connection):
        connection.execute(
            "UPDATE tickets SET no_charge = ? WHERE id = ?", (int(not expected), ticket_id)
        )
        link_clear(connection)
