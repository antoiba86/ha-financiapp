"""Save, preview and undo imports."""

import hashlib
import json
import os
import sqlite3
from collections.abc import Collection
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from .categorise import classify_new
from .db import transaction
from .importers.columns import HEADER_SEARCH_ROWS, signature
from .importers.duplicates import Stored, find_duplicates
from .importers.extract import Extract, ExtractRow, Layout, RowError, layout_signature
from .importers.readers import Table
from .matching import link_clear

# A file from an automation can wait for days until the user sees it.
DRAFT_LIFETIME = "-30 days"


@dataclass(frozen=True)
class Plan:
    """What an import would do."""

    new: list[ExtractRow]
    duplicates: list[ExtractRow]
    errors: list[RowError]
    matches: dict[int, int | None]

    @property
    def fingerprint(self) -> str:
        """Changes when the plan changes, so the user only confirms what the page showed."""
        return hashlib.sha256(repr(self).encode()).hexdigest()


def stored_transactions(connection: sqlite3.Connection, account_id: int) -> list[Stored]:
    return [
        Stored(
            id=row["id"],
            booked_on=date.fromisoformat(row["booked_on"]),
            amount_cents=row["amount_cents"],
            raw_description=row["raw_description"],
            balance_cents=row["balance_cents"],
            bank_id=row["bank_id"],
        )
        for row in connection.execute(
            "SELECT id, booked_on, amount_cents, raw_description, balance_cents, bank_id "
            "FROM transactions WHERE account_id = ? ORDER BY id",
            (account_id,),
        )
    ]


def make_plan(connection: sqlite3.Connection, account_id: int, extract: Extract) -> Plan:
    matches = find_duplicates(extract.rows, stored_transactions(connection, account_id))
    return Plan(
        new=[row for row in extract.rows if row.line not in matches],
        duplicates=[row for row in extract.rows if row.line in matches],
        errors=extract.errors,
        matches=matches,
    )


def create_draft(
    connection: sqlite3.Connection, account_id: int | None, filename: str, data: bytes
) -> int:
    """Store a file for the import reader. Without an account, the reader finds it."""
    connection.execute(
        "DELETE FROM import_drafts WHERE julianday(created_at) < julianday('now', ?)",
        (DRAFT_LIFETIME,),
    )
    if account_id is None:
        # An automation can send the same file again before the user reviews it.
        connection.execute(
            "DELETE FROM import_drafts WHERE account_id IS NULL AND status != 'reading' "
            "AND data = ?",
            (data,),
        )
    cursor = connection.execute(
        "INSERT INTO import_drafts (account_id, filename, data) VALUES (?, ?, ?)",
        (account_id, filename, data),
    )
    assert cursor.lastrowid is not None  # noqa: S101 (an INSERT always sets it)
    return cursor.lastrowid


def next_unread_draft(connection: sqlite3.Connection) -> sqlite3.Row | None:
    draft: sqlite3.Row | None = connection.execute(
        "SELECT id, account_id, filename, data, layout, attempts FROM import_drafts "
        "WHERE status = 'reading' ORDER BY id LIMIT 1"
    ).fetchone()
    return draft


def count_attempt(connection: sqlite3.Connection, draft_id: int) -> None:
    connection.execute("UPDATE import_drafts SET attempts = attempts + 1 WHERE id = ?", (draft_id,))


def finish_draft(
    connection: sqlite3.Connection, draft_id: int, table: Table, layout: Layout | None
) -> None:
    connection.execute(
        "UPDATE import_drafts SET status = 'ready', content = ?, layout = ? WHERE id = ?",
        (table.dump(), layout and dump_layout(layout), draft_id),
    )


def fail_draft(connection: sqlite3.Connection, draft_id: int, error: str) -> None:
    connection.execute(
        "UPDATE import_drafts SET status = 'failed', error = ? WHERE id = ?", (error, draft_id)
    )


def list_drafts(connection: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return the files that wait for the user or for the import reader."""
    return connection.execute(
        "SELECT draft.id, filename, status, attempts, layout, accounts.name AS account "
        "FROM import_drafts AS draft LEFT JOIN accounts ON accounts.id = account_id "
        "ORDER BY draft.id DESC"
    ).fetchall()


def percent(progress: tuple[int, int]) -> int:
    row, rows = progress
    return row * 100 // rows


def draft_label(draft: sqlite3.Row, progress: tuple[int, int] | None = None) -> str:
    if draft["status"] == "reading":
        if not draft["attempts"]:
            return "Esperando para leer el archivo…"
        if progress is None:
            return "Leyendo el archivo…"
        row, rows = (f"{number:,}".replace(",", ".") for number in progress)
        return f"Leyendo el archivo… {percent(progress)} % · fila {row} de {rows}"
    if draft["status"] == "failed":
        return "No se ha podido leer"
    if draft["account"] is None:
        return "Falta la cuenta"
    return "Listo para revisar" if draft["layout"] else "Faltan las columnas"


def dump_layout(layout: Layout) -> str:
    return json.dumps(asdict(layout))


def load_layout(text: str) -> Layout:
    return Layout(**json.loads(text))


def find_profile(connection: sqlite3.Connection, account_id: int, table: Table) -> Layout | None:
    """Return the saved layout for this file. The header can be on another row than last time."""
    profiles = {
        row["signature"]: row
        for row in connection.execute(
            "SELECT signature, columns, date_format, decimal_mark FROM import_profiles "
            "WHERE account_id = ?",
            (account_id,),
        )
    }
    for index, header in enumerate(table.rows[:HEADER_SEARCH_ROWS]):
        profile = profiles.get(signature(header))
        if profile is not None:
            return Layout(
                index,
                json.loads(profile["columns"]),
                profile["date_format"],
                profile["decimal_mark"],
            )
    return None


def other_account_with_format(
    connection: sqlite3.Connection, account_id: int, header_signature: str
) -> str | None:
    """Return another account that uses this format, when this account has never used it."""
    names = {
        row["account_id"]: str(row["name"])
        for row in connection.execute(
            "SELECT account_id, name FROM import_profiles "
            "JOIN accounts ON accounts.id = account_id WHERE signature = ? ORDER BY name DESC",
            (header_signature,),
        )
    }
    return None if account_id in names else next(reversed(names.values()), None)


def save_import(
    connection: sqlite3.Connection,
    files: Path,
    draft: sqlite3.Row,
    table: Table,
    layout: Layout,
    plan: Plan,
    include: Collection[int],
) -> int:
    """Store the new rows and the duplicates that the user wants. Call it in a transaction."""
    data: bytes = connection.execute(
        "SELECT data FROM import_drafts WHERE id = ?", (draft["id"],)
    ).fetchone()[0]
    digest = hashlib.sha256(data).hexdigest()
    batch_id = connection.execute(
        "INSERT INTO import_batches (account_id, filename, file_kind, file_sha256, error_count) "
        "VALUES (?, ?, ?, ?, ?)",
        (draft["account_id"], draft["filename"], table.kind.lower(), digest, len(plan.errors)),
    ).lastrowid
    assert batch_id is not None  # noqa: S101 (an INSERT always sets it)
    wanted = plan.new + [row for row in plan.duplicates if row.line in include]
    connection.executemany(
        "INSERT INTO transactions (account_id, batch_id, booked_on, value_on, amount_cents, "
        "balance_cents, raw_description, bank_id, bank_type, bank_name, mcc, fee_cents, tax_cents) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                draft["account_id"],
                batch_id,
                row.booked_on.isoformat(),
                row.value_on and row.value_on.isoformat(),
                row.moved_cents,
                row.balance_cents,
                row.raw_description,
                row.bank_id,
                row.bank_type,
                row.name,
                row.mcc,
                row.fee_cents,
                row.tax_cents,
            )
            for row in wanted
        ],
    )
    classify_new(connection)
    link_clear(connection)
    connection.executemany(
        "INSERT OR IGNORE INTO import_skips (batch_id, transaction_id) VALUES (?, ?)",
        [
            (batch_id, transaction_id)
            for line, transaction_id in plan.matches.items()
            if transaction_id is not None and line not in include
        ],
    )
    connection.execute(
        "INSERT INTO import_profiles (account_id, signature, columns, date_format, decimal_mark) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT (account_id, signature) DO UPDATE SET "
        "columns = excluded.columns, date_format = excluded.date_format, "
        "decimal_mark = excluded.decimal_mark",
        (
            draft["account_id"],
            layout_signature(table, layout),
            json.dumps(layout.columns),
            layout.date_format,
            layout.decimal_mark,
        ),
    )
    connection.execute("DELETE FROM import_drafts WHERE id = ?", (draft["id"],))
    store_file(original_file(files, digest, table.kind), data)
    return batch_id


def original_file(files: Path, digest: str, kind: str) -> Path:
    return files / f"{digest}.{kind.lower()}"


def store_file(path: Path, data: bytes) -> None:
    temporary = path.with_suffix(".tmp")
    with temporary.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


def list_batches(
    connection: sqlite3.Connection, batch_id: int | None = None, limit: int = 50
) -> list[sqlite3.Row]:
    """Return the newest imports, or only one of them."""
    return connection.execute(
        "SELECT batch.id, batch.filename, batch.file_kind, batch.file_sha256, batch.error_count, "
        "accounts.name AS account, date(batch.created_at, 'localtime') AS imported_on, "
        "(SELECT count(*) FROM transactions WHERE batch_id = batch.id) AS added, "
        "(SELECT count(*) FROM import_skips WHERE batch_id = batch.id) AS skipped "
        "FROM import_batches AS batch JOIN accounts ON accounts.id = batch.account_id "
        "WHERE ?1 IS NULL OR batch.id = ?1 ORDER BY batch.id DESC LIMIT ?2",
        (batch_id, limit),
    ).fetchall()


def dependent_batches(connection: sqlite3.Connection, batch_id: int) -> list[sqlite3.Row]:
    """Return the imports that skipped rows because this one already had them."""
    return connection.execute(
        "SELECT batch.id, batch.filename, date(batch.created_at, 'localtime') AS imported_on, "
        "count(*) AS skipped FROM import_skips AS skip "
        "JOIN transactions ON transactions.id = skip.transaction_id "
        "JOIN import_batches AS batch ON batch.id = skip.batch_id "
        "WHERE transactions.batch_id = ? GROUP BY batch.id ORDER BY batch.id",
        (batch_id,),
    ).fetchall()


def undo_import(connection: sqlite3.Connection, files: Path, batch_id: int) -> bool:
    """Remove an import, its transactions and its file. Return False if it does not exist."""
    with transaction(connection):
        batch = connection.execute(
            "DELETE FROM import_batches WHERE id = ? RETURNING file_sha256, file_kind", (batch_id,)
        ).fetchall()
        if not batch:
            return False
        digest, kind = batch[0]
        still_used = connection.execute(
            "SELECT 1 FROM import_batches WHERE file_sha256 = ?", (digest,)
        ).fetchone()
    if still_used is None:
        original_file(files, digest, kind).unlink(missing_ok=True)
    return True
