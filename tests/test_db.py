import sqlite3

import pytest

from app import db


def test_migrates_a_new_database_in_wal_mode(tmp_path):
    path = tmp_path / "finance.db"
    assert db.migrate(path) == len(db.MIGRATIONS)
    connection = db.connect(path)
    assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_migrating_again_keeps_data(tmp_path):
    path = tmp_path / "finance.db"
    db.migrate(path, ["CREATE TABLE a (x);"])
    db.connect(path).execute("INSERT INTO a VALUES (1)")
    assert db.migrate(path, ["CREATE TABLE a (x);", "ALTER TABLE a ADD COLUMN y;"]) == 2
    assert tuple(db.connect(path).execute("SELECT * FROM a").fetchone()) == (1, None)


def test_failed_migration_leaves_nothing_behind(tmp_path):
    path = tmp_path / "finance.db"
    with pytest.raises(sqlite3.Error):
        db.migrate(
            path, ["CREATE TABLE a (x);", "CREATE TABLE b (x); INSERT INTO missing VALUES (1);"]
        )
    connection = db.connect(path)
    assert db.schema_version(connection) == 1
    tables = [row["name"] for row in connection.execute("SELECT name FROM sqlite_master")]
    assert tables == ["a"]


def test_refuses_a_database_from_a_newer_version(tmp_path):
    path = tmp_path / "finance.db"
    db.migrate(path, ["CREATE TABLE a (x);", "CREATE TABLE b (x);"])
    with pytest.raises(db.DatabaseTooNewError):
        db.migrate(path, ["CREATE TABLE a (x);"])
