"""Read the uploaded extracts in the background, one at a time."""

import logging
import sqlite3
import threading
from pathlib import Path

from . import db, imports, intake
from .importers.columns import header_choices
from .importers.extract import Layout, LayoutError, detect_layout
from .importers.readers import ReadError, Table, read_table

# A file that stops the app must not stop it again at every start.
MAX_ATTEMPTS = 3
UNEXPECTED = "No hemos podido leer el archivo. Consulta el registro de la aplicación."
INTERRUPTED = "La lectura se ha interrumpido varias veces. Sube el archivo otra vez."


class ImportReader:
    """The queue is in the database, so a restart does not lose a file."""

    def __init__(self, database: Path, files: Path) -> None:
        self._database = database
        self._files = files
        self._one_at_a_time = threading.Lock()
        self._thread: threading.Thread | None = None
        self._progress: tuple[int, int, int] | None = None
        self._cancelled: int | None = None
        self._outcomes: dict[int, intake.Outcome] = {}
        self._finished = threading.Condition()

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

    def outcome(self, draft_id: int, seconds: float) -> intake.Outcome | None:
        """Wait for the result of a file without an account. None means that it is still read."""
        with self._finished:
            self._finished.wait_for(lambda: draft_id in self._outcomes, seconds)
            return self._outcomes.pop(draft_id, None)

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
            self._fail(connection, draft, INTERRUPTED)
            return
        imports.count_attempt(connection, draft["id"])

        def progress(row: int, rows: int) -> None:
            if self._cancelled == draft["id"]:
                raise ReadError("Lectura cancelada.")
            self._progress = (draft["id"], row, rows)

        try:
            table = read_table(draft["data"], progress)
            layout = _find_layout(connection, draft, table)
            if draft["account_id"] is None:
                outcome = intake.import_file(connection, self._files, draft["id"], table, layout)
                self._report(draft, outcome)
            else:
                imports.finish_draft(connection, draft["id"], table, layout)
        except (ReadError, LayoutError) as error:
            self._fail(connection, draft, str(error))
        except Exception:
            logging.exception("Could not read import draft %s", draft["id"])
            self._fail(connection, draft, UNEXPECTED)

    def _fail(self, connection: sqlite3.Connection, draft: sqlite3.Row, error: str) -> None:
        imports.fail_draft(connection, draft["id"], error)
        if draft["account_id"] is None:
            self._report(draft, intake.Outcome("failed", f"«{draft['filename']}»: {error}"))

    def _report(self, draft: sqlite3.Row, outcome: intake.Outcome) -> None:
        logging.info("Import draft %s without an account: %s", draft["id"], outcome.status)
        with self._finished:
            self._outcomes[draft["id"]] = outcome
            self._finished.notify_all()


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
