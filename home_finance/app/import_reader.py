"""Read the uploaded extracts in the background, one at a time."""

import logging
import sqlite3
import threading
from pathlib import Path

from . import db, imports
from .importers.columns import header_choices
from .importers.extract import Layout, LayoutError, detect_layout
from .importers.readers import ReadError, Table, read_table

# A file that stops the app must not stop it again at every start.
MAX_ATTEMPTS = 3
UNEXPECTED = "No hemos podido leer el archivo. Consulta el registro de la aplicación."
INTERRUPTED = "La lectura se ha interrumpido varias veces. Sube el archivo otra vez."


class ImportReader:
    """The queue is in the database, so a restart does not lose a file."""

    def __init__(self, database: Path) -> None:
        self._database = database
        self._one_at_a_time = threading.Lock()
        self._thread: threading.Thread | None = None
        self._progress: tuple[int, int, int] | None = None
        self._cancelled: int | None = None

    def wake(self) -> None:
        """Read the waiting files without making the caller wait."""
        self._thread = threading.Thread(target=self._run, name="import-reader", daemon=True)
        self._thread.start()

    def progress(self, draft_id: int) -> tuple[int, int] | None:
        """Return the row that is read and the number of rows, if this file is read now."""
        progress = self._progress
        if progress is None or progress[0] != draft_id or progress[1] > progress[2]:
            return None
        return progress[1:]

    def cancel(self, draft_id: int) -> None:
        """Stop the reading of a deleted draft, so that the next file does not wait for it."""
        self._cancelled = draft_id

    def wait(self) -> None:
        """Wait until no file is waiting. The tests use it."""
        if self._thread is not None:
            self._thread.join()

    def _run(self) -> None:
        with self._one_at_a_time:
            connection = db.connect(self._database)
            try:
                while (draft := imports.next_unread_draft(connection)) is not None:
                    self._read_draft(connection, draft)
            finally:
                connection.close()

    def _read_draft(self, connection: sqlite3.Connection, draft: sqlite3.Row) -> None:
        if draft["attempts"] >= MAX_ATTEMPTS:
            imports.fail_draft(connection, draft["id"], INTERRUPTED)
            return
        imports.count_attempt(connection, draft["id"])

        def progress(row: int, rows: int) -> None:
            if self._cancelled == draft["id"]:
                raise ReadError("Lectura cancelada.")
            self._progress = (draft["id"], row, rows)

        try:
            table = read_table(draft["data"], progress)
            layout = _find_layout(connection, draft, table)
        except (ReadError, LayoutError) as error:
            imports.fail_draft(connection, draft["id"], str(error))
        except Exception:
            logging.exception("Could not read import draft %s", draft["id"])
            imports.fail_draft(connection, draft["id"], UNEXPECTED)
        else:
            imports.finish_draft(connection, draft["id"], table, layout)


def _find_layout(connection: sqlite3.Connection, draft: sqlite3.Row, table: Table) -> Layout | None:
    """Return None when the user must assign the columns."""
    if draft["layout"]:
        return imports.load_layout(draft["layout"])
    try:
        return imports.find_profile(connection, draft["account_id"], table) or detect_layout(table)
    except LayoutError:
        if not header_choices(table.rows):
            raise
        return None
