"""Settings that the user changes in the app."""

import sqlite3

from .periods import MonthRule


def month_rule(connection: sqlite3.Connection) -> MonthRule:
    row = connection.execute("SELECT value FROM settings WHERE key = 'month_start'").fetchone()
    return MonthRule(int(row[0])) if row else MonthRule()


def save_month_start(connection: sqlite3.Connection, day: int) -> None:
    connection.execute(
        "INSERT INTO settings (key, value) VALUES ('month_start', ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (str(day),),
    )
