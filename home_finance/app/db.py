"""SQLite connection and numbered migrations."""

import sqlite3
from pathlib import Path

# Migration N is MIGRATIONS[N - 1]. Never edit one that has been released: add a new one.
MIGRATIONS = [
    """
    CREATE TABLE accounts (
        id INTEGER PRIMARY KEY,
        name TEXT NOT NULL COLLATE NOCASE UNIQUE,
        bank TEXT NOT NULL,
        currency TEXT NOT NULL DEFAULT 'EUR',
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
    );
    """,
]


class DatabaseTooNewError(RuntimeError):
    """The database was written by a newer version of the app."""


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


def schema_version(connection: sqlite3.Connection) -> int:
    return int(connection.execute("PRAGMA user_version").fetchone()[0])


def migrate(path: Path, migrations: list[str] = MIGRATIONS) -> int:
    """Bring the database up to date and return its version.

    Each migration and its version number are saved together, or not at all.
    """
    connection = connect(path)
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        current = schema_version(connection)
        if current > len(migrations):
            raise DatabaseTooNewError(
                f"Database version {current} is newer than this app supports ({len(migrations)}). "
                "Install the newer app version or restore a backup."
            )
        for number, sql in enumerate(migrations[current:], start=current + 1):
            try:
                connection.executescript(
                    f"BEGIN IMMEDIATE;\n{sql}\nPRAGMA user_version = {number};\nCOMMIT;"
                )
            except sqlite3.Error:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
        return schema_version(connection)
    finally:
        connection.close()
