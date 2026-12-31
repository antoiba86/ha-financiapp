"""SQLite connection and numbered migrations."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .importers.columns import normalise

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
    """
    CREATE TABLE import_profiles (
        id INTEGER PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
        signature TEXT NOT NULL,
        columns TEXT NOT NULL,
        date_format TEXT NOT NULL,
        decimal_mark TEXT NOT NULL,
        UNIQUE (account_id, signature)
    ) STRICT;

    -- An uploaded file that waits for the user to confirm it.
    CREATE TABLE import_drafts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL REFERENCES accounts (id) ON DELETE CASCADE,
        filename TEXT NOT NULL,
        data BLOB NOT NULL,
        layout TEXT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
    ) STRICT;

    CREATE TABLE import_batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER NOT NULL REFERENCES accounts (id),
        filename TEXT NOT NULL,
        file_kind TEXT NOT NULL,
        file_sha256 TEXT NOT NULL,
        error_count INTEGER NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
    ) STRICT;

    CREATE TABLE transactions (
        id INTEGER PRIMARY KEY,
        account_id INTEGER NOT NULL REFERENCES accounts (id),
        batch_id INTEGER REFERENCES import_batches (id) ON DELETE CASCADE,
        booked_on TEXT NOT NULL,
        value_on TEXT,
        amount_cents INTEGER NOT NULL,
        balance_cents INTEGER,
        raw_description TEXT NOT NULL,
        bank_id TEXT,
        bank_type TEXT,
        bank_name TEXT,
        mcc TEXT,
        fee_cents INTEGER NOT NULL DEFAULT 0,
        tax_cents INTEGER NOT NULL DEFAULT 0
    ) STRICT;
    CREATE INDEX transactions_by_account ON transactions (account_id, booked_on);
    CREATE INDEX transactions_by_batch ON transactions (batch_id);

    -- Rows that a batch did not import, because the transaction was already stored.
    CREATE TABLE import_skips (
        batch_id INTEGER NOT NULL REFERENCES import_batches (id) ON DELETE CASCADE,
        transaction_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
        PRIMARY KEY (batch_id, transaction_id)
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX import_skips_by_transaction ON import_skips (transaction_id);
    """,
    """
    -- A draft is 'reading', 'ready' or 'failed'. "content" holds the cells of a file that was read.
    ALTER TABLE import_drafts ADD COLUMN status TEXT NOT NULL DEFAULT 'reading';
    ALTER TABLE import_drafts ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE import_drafts ADD COLUMN content TEXT;
    ALTER TABLE import_drafts ADD COLUMN error TEXT;
    """,
    """
    -- "key" names an initial category for the code, because the user can rename it.
    CREATE TABLE categories (
        id INTEGER PRIMARY KEY,
        key TEXT UNIQUE,
        name TEXT NOT NULL COLLATE NOCASE UNIQUE,
        kind TEXT NOT NULL CHECK (kind IN ('expense', 'income'))
    ) STRICT;
    INSERT INTO categories (key, name, kind) VALUES
        ('groceries', 'Supermercado', 'expense'),
        ('restaurants', 'Restaurantes', 'expense'),
        ('housing', 'Vivienda', 'expense'),
        ('utilities', 'Suministros', 'expense'),
        ('transport', 'Transporte', 'expense'),
        ('health', 'Salud', 'expense'),
        ('kids', 'Niños', 'expense'),
        ('clothes', 'Ropa', 'expense'),
        ('home', 'Hogar', 'expense'),
        ('leisure', 'Ocio', 'expense'),
        ('subscriptions', 'Suscripciones', 'expense'),
        ('insurance', 'Seguros', 'expense'),
        ('taxes', 'Impuestos', 'expense'),
        ('income', 'Ingresos', 'income'),
        ('other', 'Otros', 'expense');

    -- The newest rule wins, so the ids are never used again.
    CREATE TABLE rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        match_type TEXT NOT NULL CHECK (match_type IN ('merchant', 'contains')),
        pattern TEXT NOT NULL,
        words TEXT NOT NULL,
        type TEXT NOT NULL CHECK (type IN ('normal', 'transfer', 'cash')),
        category_id INTEGER REFERENCES categories (id) ON DELETE CASCADE,
        UNIQUE (match_type, words)
    ) STRICT;

    ALTER TABLE transactions ADD COLUMN merchant TEXT;
    ALTER TABLE transactions ADD COLUMN type TEXT NOT NULL DEFAULT 'normal'
        CHECK (type IN ('normal', 'transfer', 'cash'));
    ALTER TABLE transactions ADD COLUMN category_id INTEGER
        REFERENCES categories (id) ON DELETE SET NULL;
    -- 'rule', 'user', 'merchant' (an earlier choice) or 'bank' (shop, shop type or movement type).
    ALTER TABLE transactions ADD COLUMN category_source TEXT;
    ALTER TABLE transactions ADD COLUMN rule_id INTEGER REFERENCES rules (id) ON DELETE SET NULL;
    CREATE INDEX transactions_by_merchant ON transactions (merchant);
    CREATE INDEX transactions_by_category ON transactions (category_id);
    CREATE INDEX transactions_by_rule ON transactions (rule_id);
    CREATE INDEX transactions_by_amount ON transactions (amount_cents, booked_on);

    -- Pairs that look like a transfer between accounts, and are not.
    CREATE TABLE refused_transfers (
        out_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
        in_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
        PRIMARY KEY (out_id, in_id)
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX refused_transfers_by_in ON refused_transfers (in_id);
    """,
    """
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    ) STRICT, WITHOUT ROWID;

    -- The balance at the end of a day, that the user writes when the bank gives none.
    ALTER TABLE accounts ADD COLUMN known_balance_cents INTEGER;
    ALTER TABLE accounts ADD COLUMN known_balance_on TEXT;
    """,
    """
    ALTER TABLE categories ADD COLUMN monthly_budget_cents INTEGER
        CHECK (monthly_budget_cents > 0);

    -- The user can have a category with this name already.
    INSERT OR IGNORE INTO categories (name, kind) VALUES ('Inversiones', 'expense');
    UPDATE categories SET key = 'investments' WHERE name = 'Inversiones';

    -- Everything counts until the user says that it does not. Without a merchant, the app
    -- classifies the transaction again when it starts.
    UPDATE transactions SET type = 'normal', category_source = NULL, merchant = NULL
        WHERE type = 'transfer' AND category_source = 'bank';
    """,
    """
    -- These direct debits had the words of the bank as their merchant, and not the company. The
    -- app names them again when it starts. A rule for the wrong name cannot follow them, so its
    -- category becomes a choice of the user.
    UPDATE transactions SET category_source = 'user', rule_id = NULL
        WHERE rule_id IN (SELECT id FROM rules WHERE match_type = 'merchant')
        AND (normalise(raw_description) LIKE 'adeudo a su cargo%' OR merchant LIKE '%cpvr');
    UPDATE transactions SET merchant = NULL
        WHERE normalise(raw_description) LIKE 'adeudo a su cargo%' OR merchant LIKE '%cpvr';
    """,
    """
    -- A rule can give a name, a category or both.
    ALTER TABLE rules ADD COLUMN name TEXT;
    ALTER TABLE rules ADD COLUMN sets_category INTEGER NOT NULL DEFAULT 1
        CHECK (sets_category IN (0, 1));

    -- "merchant" is the name that the user sees. "bank_merchant" is the name from the bank text,
    -- and "own_name" is the one that the user wrote for this transaction only.
    ALTER TABLE transactions ADD COLUMN bank_merchant TEXT;
    ALTER TABLE transactions ADD COLUMN own_name TEXT;
    ALTER TABLE transactions ADD COLUMN name_rule_id INTEGER
        REFERENCES rules (id) ON DELETE SET NULL;
    UPDATE transactions SET bank_merchant = merchant;
    CREATE INDEX transactions_by_bank_merchant ON transactions (bank_merchant);
    CREATE INDEX transactions_by_name_rule ON transactions (name_rule_id);
    """,
    """
    -- A file from an automation waits without an account. SQLite cannot remove NOT NULL from a
    -- column, so this makes the table again. Its counter stays, so an id is never used twice.
    ALTER TABLE import_drafts RENAME TO old_drafts;
    CREATE TABLE import_drafts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id INTEGER REFERENCES accounts (id) ON DELETE CASCADE,
        filename TEXT NOT NULL,
        data BLOB NOT NULL,
        layout TEXT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
        status TEXT NOT NULL DEFAULT 'reading',
        attempts INTEGER NOT NULL DEFAULT 0,
        content TEXT,
        error TEXT
    ) STRICT;
    INSERT INTO import_drafts (id, account_id, filename, data, layout, created_at, status,
        attempts, content, error)
        SELECT id, account_id, filename, data, layout, created_at, status, attempts, content, error
        FROM old_drafts;
    DELETE FROM sqlite_sequence WHERE name = 'import_drafts';
    UPDATE sqlite_sequence SET name = 'import_drafts' WHERE name = 'old_drafts';
    DROP TABLE old_drafts;
    """,
    """
    -- How often the merchant charges, in months, when the user says it. 0 means never.
    ALTER TABLE transactions ADD COLUMN repeats INTEGER
        CHECK (repeats IN (0, 1, 2, 3, 6, 12));
    -- What the user bought, because the bank only names the shop.
    ALTER TABLE transactions ADD COLUMN product TEXT;
    """,
    """
    CREATE TABLE tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_sha256 TEXT NOT NULL UNIQUE,
        file_kind TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued'
            CHECK (status IN ('queued', 'processing', 'needs_review', 'confirmed', 'failed')),
        -- Degrees to the right. NULL lets the app choose.
        turn INTEGER CHECK (turn IN (0, 90, 180, 270)),
        failures INTEGER NOT NULL DEFAULT 0,
        interruptions INTEGER NOT NULL DEFAULT 0,
        next_try_at TEXT,
        error TEXT,
        merchant TEXT,
        purchased_on TEXT,
        purchased_at TEXT,
        total_cents INTEGER,
        -- The bank charge. It is less than the total when points pay a part.
        card_cents INTEGER,
        payment_method TEXT CHECK (payment_method IN ('card', 'cash', 'other')),
        model TEXT,
        raw_json TEXT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
    ) STRICT;
    CREATE TABLE ticket_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket_id INTEGER NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
        raw_name TEXT NOT NULL,
        name TEXT NOT NULL,
        -- Thousandths, because a weight has three decimals.
        quantity_milli INTEGER,
        unit TEXT CHECK (unit IN ('ud', 'kg', 'l')),
        unit_price_cents INTEGER,
        total_cents INTEGER
    ) STRICT;
    CREATE INDEX ticket_items_by_ticket ON ticket_items (ticket_id);
    """,
    """
    -- The bank charge of a ticket. 'auto' is a link of the app, and 'user' is one of the user.
    CREATE TABLE ticket_matches (
        ticket_id INTEGER PRIMARY KEY REFERENCES tickets (id) ON DELETE CASCADE,
        transaction_id INTEGER NOT NULL UNIQUE REFERENCES transactions (id) ON DELETE CASCADE,
        confirmed_by TEXT NOT NULL CHECK (confirmed_by IN ('auto', 'user'))
    ) STRICT;

    -- Pairs that look right, and are not.
    CREATE TABLE refused_matches (
        ticket_id INTEGER NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
        transaction_id INTEGER NOT NULL REFERENCES transactions (id) ON DELETE CASCADE,
        PRIMARY KEY (ticket_id, transaction_id)
    ) STRICT, WITHOUT ROWID;
    CREATE INDEX refused_matches_by_transaction ON refused_matches (transaction_id);

    -- The user says that the bank will never show this ticket.
    ALTER TABLE tickets ADD COLUMN no_charge INTEGER NOT NULL DEFAULT 0
        CHECK (no_charge IN (0, 1));
    """,
]


class DatabaseTooNewError(RuntimeError):
    """The database was written by a newer version of the app."""


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.create_function("normalise", 1, normalise, deterministic=True)
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA synchronous = NORMAL")
    return connection


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Save every change in the block, or none of them."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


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
