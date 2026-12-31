"""Import a file from an automation: find its account, and save it if nothing is in doubt."""

import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

from . import imports
from .db import transaction
from .importers.columns import normalise
from .importers.duplicates import Stored, find_duplicates
from .importers.extract import ExtractRow, Layout, parse_extract
from .importers.readers import Table


@dataclass(frozen=True)
class Outcome:
    """What happened to a file. An automation reads these names, so do not change them."""

    status: Literal["imported", "needs_review", "failed", "reading"]
    message: str
    account: str | None = None
    new: int = 0
    duplicates: int = 0
    errors: int = 0


def import_file(
    connection: sqlite3.Connection,
    files: Path,
    draft_id: int,
    table: Table,
    guess: Layout | None,
) -> Outcome:
    """Save the file, or leave it for the user with the layout that the app guesses."""
    with transaction(connection):
        draft = _find_draft(connection, draft_id)
        if draft is None:
            return Outcome("failed", "El archivo ya no está pendiente.")
        choice = find_account(connection, table)
        if choice is None:
            imports.finish_draft(connection, draft_id, table, guess)
            message = f"No está claro de qué cuenta es «{draft['filename']}». Elígela en Importar."
            return Outcome("needs_review", message)
        account, layout = choice
        connection.execute(
            "UPDATE import_drafts SET account_id = ? WHERE id = ?", (account["id"], draft_id)
        )
        extract = parse_extract(table, layout, account["currency"])
        plan = imports.make_plan(connection, account["id"], extract)
        new, repeated, errors = len(plan.new), len(plan.duplicates), len(plan.errors)
        name = str(account["name"])
        if errors or not extract.rows:
            imports.finish_draft(connection, draft_id, table, layout)
            problem = (
                _count(errors, "fila con error", "filas con error")
                if errors
                else "el archivo no tiene movimientos"
            )
            message = f"{name}: {problem}. Revísalo en Importar."
            return Outcome("needs_review", message, name, new, repeated, errors)
        if new:
            draft = _find_draft(connection, draft_id)
            assert draft is not None  # noqa: S101 (the transaction keeps it)
            imports.save_import(connection, files, draft, table, layout, plan, ())
        else:
            connection.execute("DELETE FROM import_drafts WHERE id = ?", (draft_id,))
    message = (
        f"{name}: {_count(new, 'nuevo', 'nuevos')}, {_count(repeated, 'repetido', 'repetidos')}."
    )
    return Outcome("imported", message, name, new, repeated)


def _find_draft(connection: sqlite3.Connection, draft_id: int) -> sqlite3.Row | None:
    draft: sqlite3.Row | None = connection.execute(
        "SELECT id, account_id, filename FROM import_drafts WHERE id = ?", (draft_id,)
    ).fetchone()
    return draft


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def find_account(connection: sqlite3.Connection, table: Table) -> tuple[sqlite3.Row, Layout] | None:
    """Return the account of a file and its saved layout, or None when there is any doubt."""
    sure, possible, unused = [], [], []
    for account in connection.execute("SELECT id, name, bank, currency FROM accounts ORDER BY id"):
        layout = imports.find_profile(connection, account["id"], table)
        if layout is None:
            unused.append(normalise(account["bank"]))
            continue
        rows = parse_extract(table, layout, account["currency"]).rows
        belongs = follows(rows, imports.stored_transactions(connection, account["id"]))
        if belongs:
            sure.append((account, layout))
        elif belongs is None:
            possible.append((account, layout))
    if sure:
        return sure[0] if len(sure) == 1 else None
    if len(possible) != 1:
        return None
    # The file can also be the first one of another account in the same bank.
    return None if normalise(possible[0][0]["bank"]) in unused else possible[0]


def follows(rows: Sequence[ExtractRow], stored: Sequence[Stored]) -> bool | None:
    """Say if a file belongs with the stored transactions. None means that nothing shows it."""
    if not rows or not stored:
        return None
    first, last = min(row.booked_on for row in rows), max(row.booked_on for row in rows)
    repeated = {item for item in find_duplicates(rows, stored).values() if item is not None}
    # An extract has every transaction between its first and its last day.
    absent = [item for item in stored if first < item.booked_on < last and item.id not in repeated]
    if len(repeated) > len(absent):
        return True
    if absent:
        return False
    return _continues(rows, stored, first)


def _continues(rows: Sequence[ExtractRow], stored: Sequence[Stored], first: date) -> bool | None:
    """Compare the balance before the file with the last one that is stored."""
    earlier = [item for item in stored if item.booked_on <= first]
    if not earlier:
        return None
    last = max(item.booked_on for item in earlier)
    # The bank can list the transactions of a day in any order, so look at the whole day.
    before = {item.balance_cents for item in earlier if item.booked_on == last} - {None}
    openings = {
        row.balance_cents - row.moved_cents
        for row in rows
        if row.booked_on == first and row.balance_cents is not None
    }
    if not before or not openings:
        return None
    return not before.isdisjoint(openings)
