"""Tickets in the database. The queue is there too, so a restart does not lose a ticket."""

import hashlib
import sqlite3
from datetime import date
from pathlib import Path

from ..db import transaction
from ..imports import original_file, store_file
from ..matching import link_clear
from .reading import Item, Ticket

MAX_INTERRUPTIONS = 3
INTERRUPTED = "La lectura se ha interrumpido varias veces."
# Minutes until the next try, while Ollama does not answer.
WAITS = (1, 2, 5, 15, 30)


def add_ticket(
    connection: sqlite3.Connection,
    files: Path,
    data: bytes,
    kind: str,
    known: tuple[Ticket, str] | None = None,
) -> int | None:
    """Store a file and put it in the queue. Return None if the app already has it.

    If the data and its status are already known, nobody has to read the file.
    """
    digest = hashlib.sha256(data).hexdigest()
    path = original_file(files, digest, kind)
    with transaction(connection):
        ticket_id = connection.execute(
            "INSERT INTO tickets (file_sha256, file_kind, status) VALUES (?, ?, ?) "
            "ON CONFLICT DO NOTHING RETURNING id",
            (digest, kind, known[1] if known else "queued"),
        ).fetchone()
        if ticket_id is None:
            return None
        if known:
            _write(connection, ticket_id[0], known[0])
        store_file(path, data)
    return int(ticket_id[0])


def find_by_file(connection: sqlite3.Connection, data: bytes) -> int:
    """Return the ticket that has this file."""
    digest = hashlib.sha256(data).hexdigest()
    return int(
        connection.execute("SELECT id FROM tickets WHERE file_sha256 = ?", (digest,)).fetchone()[0]
    )


def find_ticket(connection: sqlite3.Connection, ticket_id: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = connection.execute(
        "SELECT * FROM tickets WHERE id = ?", (ticket_id,)
    ).fetchone()
    return row


def list_tickets(connection: sqlite3.Connection, limit: int = 200) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT id, status, merchant, purchased_on, total_cents, failures, error, "
        "date(created_at, 'localtime') AS added_on FROM tickets "
        "ORDER BY coalesce(purchased_on, date(created_at, 'localtime')) DESC, id DESC LIMIT ?",
        (limit,),
    ).fetchall()


def count_to_review(connection: sqlite3.Connection) -> int:
    return int(
        connection.execute(
            "SELECT count(*) FROM tickets WHERE status IN ('needs_review', 'failed')"
        ).fetchone()[0]
    )


def list_items(connection: sqlite3.Connection, ticket_id: int) -> list[sqlite3.Row]:
    return connection.execute(
        "SELECT * FROM ticket_items WHERE ticket_id = ? ORDER BY id", (ticket_id,)
    ).fetchall()


def load_ticket(row: sqlite3.Row, items: list[sqlite3.Row]) -> Ticket:
    return Ticket(
        merchant=row["merchant"],
        purchased_on=date.fromisoformat(row["purchased_on"]) if row["purchased_on"] else None,
        purchased_at=row["purchased_at"],
        total_cents=row["total_cents"],
        card_cents=row["card_cents"],
        payment_method=row["payment_method"],
        items=tuple(
            Item(
                raw_name=item["raw_name"],
                name=item["name"],
                total_cents=item["total_cents"],
                quantity_milli=item["quantity_milli"],
                unit=item["unit"],
                unit_price_cents=item["unit_price_cents"],
            )
            for item in items
        ),
    )


def requeue_interrupted(connection: sqlite3.Connection) -> None:
    """Put back the ticket that the app was reading when it stopped."""
    connection.execute(
        "UPDATE tickets SET interruptions = interruptions + 1, "
        "status = iif(interruptions + 1 >= ?1, 'failed', 'queued'), "
        "error = iif(interruptions + 1 >= ?1, ?2, error) WHERE status = 'processing'",
        (MAX_INTERRUPTIONS, INTERRUPTED),
    )


def take_next(connection: sqlite3.Connection) -> sqlite3.Row | None:
    """Return the oldest ticket that is due, and mark it as being read."""
    rows = connection.execute(
        "UPDATE tickets SET status = 'processing' WHERE id = (SELECT id FROM tickets "
        "WHERE status = 'queued' AND coalesce(julianday(next_try_at) <= julianday('now'), 1) "
        "ORDER BY id LIMIT 1) RETURNING *"
    ).fetchall()
    return rows[0] if rows else None


def seconds_to_next(connection: sqlite3.Connection) -> float | None:
    """Return how long the queue waits, or None if it is empty."""
    days = connection.execute(
        "SELECT min(coalesce(julianday(next_try_at) - julianday('now'), 0)) FROM tickets "
        "WHERE status = 'queued'"
    ).fetchone()[0]
    return None if days is None else max(0.0, days * 86400)


def wait_for_model(connection: sqlite3.Connection, ticket: sqlite3.Row, error: str) -> None:
    """Put the ticket back. All the queue waits, because no other ticket can be read either."""
    minutes = WAITS[min(ticket["failures"], len(WAITS) - 1)]
    with transaction(connection):
        connection.execute(
            "UPDATE tickets SET status = 'queued', failures = failures + 1, error = ? "
            "WHERE id = ? AND status = 'processing'",
            (error, ticket["id"]),
        )
        connection.execute(
            "UPDATE tickets SET next_try_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now', ?) "
            "WHERE status = 'queued'",
            (f"+{minutes} minutes",),
        )


def fail(connection: sqlite3.Connection, ticket_id: int, error: str) -> None:
    connection.execute(
        "UPDATE tickets SET status = 'failed', error = ? WHERE id = ? AND status = 'processing'",
        (error, ticket_id),
    )


def save_reading(
    connection: sqlite3.Connection,
    ticket_id: int,
    ticket: Ticket,
    status: str,
    *,
    turn: int,
    model: str,
    answer: str,
) -> None:
    """Save what the model read, unless the user deleted or wrote the ticket meanwhile."""
    with transaction(connection):
        changed = connection.execute(
            "UPDATE tickets SET status = ?, turn = ?, model = ?, raw_json = ?, error = NULL, "
            "failures = 0, interruptions = 0, next_try_at = NULL "
            "WHERE id = ? AND status = 'processing'",
            (status, turn, model, answer, ticket_id),
        )
        if changed.rowcount:
            _write(connection, ticket_id, ticket)


def save_user_ticket(connection: sqlite3.Connection, ticket_id: int, ticket: Ticket) -> None:
    """Save what the user wrote. It is always right."""
    with transaction(connection):
        connection.execute(
            "UPDATE tickets SET status = 'confirmed', error = NULL, next_try_at = NULL "
            "WHERE id = ?",
            (ticket_id,),
        )
        _write(connection, ticket_id, ticket)


def _write(connection: sqlite3.Connection, ticket_id: int, ticket: Ticket) -> None:
    connection.execute(
        "UPDATE tickets SET merchant = ?, purchased_on = ?, purchased_at = ?, total_cents = ?, "
        "card_cents = ?, payment_method = ? WHERE id = ?",
        (
            ticket.merchant,
            ticket.purchased_on.isoformat() if ticket.purchased_on else None,
            ticket.purchased_at,
            ticket.total_cents,
            ticket.card_cents,
            ticket.payment_method,
            ticket_id,
        ),
    )
    connection.execute("DELETE FROM ticket_items WHERE ticket_id = ?", (ticket_id,))
    connection.executemany(
        "INSERT INTO ticket_items (ticket_id, raw_name, name, quantity_milli, unit, "
        "unit_price_cents, total_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (
                ticket_id,
                item.raw_name,
                item.name or item.raw_name,
                item.quantity_milli,
                item.unit,
                item.unit_price_cents,
                item.total_cents,
            )
            for item in ticket.items
        ],
    )
    link_clear(connection)


def read_again(connection: sqlite3.Connection, ticket_id: int, turn: int) -> bool:
    """Put the ticket in the queue again. Return False if it does not exist or is being read."""
    changed = connection.execute(
        "UPDATE tickets SET status = 'queued', turn = ?, error = NULL, failures = 0, "
        "interruptions = 0, next_try_at = NULL WHERE id = ? AND status != 'processing'",
        (turn, ticket_id),
    )
    return changed.rowcount > 0


def delete_ticket(connection: sqlite3.Connection, files: Path, ticket_id: int) -> bool:
    rows = connection.execute(
        "DELETE FROM tickets WHERE id = ? RETURNING file_sha256, file_kind", (ticket_id,)
    ).fetchall()
    if not rows:
        return False
    original_file(files, *rows[0]).unlink(missing_ok=True)
    return True
