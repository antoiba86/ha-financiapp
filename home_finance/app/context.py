"""What a page needs from the running app."""

import sqlite3
from pathlib import Path

from flask import current_app, g

from . import db
from .import_reader import ImportReader
from .tickets.queue import TicketReader


def get_db() -> sqlite3.Connection:
    """Return the connection of this request."""
    if "db" not in g:
        g.db = db.connect(current_app.config["DATABASE"])
    connection: sqlite3.Connection = g.db
    return connection


def get_files() -> Path:
    """Return the folder of the original extracts."""
    files: Path = current_app.config["FILES"]
    return files


def get_reader() -> ImportReader:
    reader: ImportReader = current_app.extensions["import_reader"]
    return reader


def get_ticket_reader() -> TicketReader:
    reader: TicketReader = current_app.extensions["ticket_reader"]
    return reader
